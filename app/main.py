"""Composition root: builds every dependency once and starts long polling."""

from __future__ import annotations

import logging
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    ErrorEvent,
)

from app.config import Settings, get_settings
from app.db.database import Database
from app.db.models import PostKind
from app.db.repositories import (
    ChatDefaults,
    ChatRepository,
    ScheduleRepository,
    SnapshotRepository,
)
from app.handlers import build_root_router
from app.middlewares import ChatSettingsMiddleware
from app.services.admins import AdminCache
from app.services.cooldown import Cooldown
from app.services.http import HttpClient
from app.services.promo import PromoFooterMiddleware, PromoService, PromoSettings
from app.services.providers import ContentProvider, ContentService
from app.services.providers.crypto import CryptoProvider
from app.services.providers.currency import CurrencyProvider
from app.services.providers.weather import WeatherProvider
from app.services.scheduler import Scheduler
from app.services.tasks import MessageJanitor, TaskRunner
from app.services.welcome import WelcomeService

logger = logging.getLogger(__name__)

# Only subscribe to update types the bot actually handles: less traffic, less CPU.
ALLOWED_UPDATES = ["message", "callback_query", "chat_member", "my_chat_member"]


def member_commands(crypto: bool) -> list[BotCommand]:
    return [
        BotCommand(command="weather", description="Ob-havo"),
        BotCommand(command="rates", description="Valyuta kurslari"),
        *([BotCommand(command="crypto", description="Kripto narxlari")] if crypto else []),
        BotCommand(command="help", description="Yordam"),
    ]


def admin_commands(crypto: bool) -> list[BotCommand]:
    return [
        *member_commands(crypto),
        BotCommand(command="settings", description="Sozlamalar"),
        BotCommand(command="setwelcome", description="Kutib olish matni"),
        BotCommand(command="setcity", description="Ob-havo shahri"),
        BotCommand(command="addpost", description="Rejalashtirilgan xabar qo'shish"),
        BotCommand(command="posts", description="Rejalashtirilgan xabarlar"),
    ]


def build_content_service(
    config: Settings, http: HttpClient, db: Database
) -> tuple[ContentService, WeatherProvider, CurrencyProvider]:
    weather = WeatherProvider(http)
    rates = CurrencyProvider(
        http,
        config.currencies,
        config.rate_banks,
        config.rates_region,
        SnapshotRepository(db),
        config.default_timezone,
        config.rates_refresh_time,
        pause_between_banks=config.rates_request_pause,
    )
    providers: dict[PostKind, ContentProvider] = {
        PostKind.WEATHER: weather,
        PostKind.RATES: rates,
    }
    if config.crypto_enabled:
        providers[PostKind.CRYPTO] = CryptoProvider(http, config.crypto_ids)
    content = ContentService(providers)
    return content, weather, rates


async def _set_commands(bot: Bot, crypto: bool) -> None:
    members = member_commands(crypto)
    await bot.set_my_commands(members, scope=BotCommandScopeAllPrivateChats())
    await bot.set_my_commands(members, scope=BotCommandScopeAllGroupChats())
    await bot.set_my_commands(admin_commands(crypto), scope=BotCommandScopeAllChatAdministrators())


async def _on_error(event: ErrorEvent) -> bool:
    logger.error("Unhandled error in update %s", event.update.update_id, exc_info=event.exception)
    return True


def create_bot(config: Settings, **kwargs: Any) -> Bot:
    bot = Bot(
        token=config.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
        **kwargs,
    )
    promo = PromoService(
        PromoSettings(
            enabled=True,
            text=config.taxi_bot_text,
            url=config.taxi_bot_url,
            link_text=config.taxi_bot_link_text,
        )
    )
    bot.session.middleware(PromoFooterMiddleware(promo))
    bot.promo_service = promo  # type: ignore[attr-defined]  # shared with build_dispatcher
    return bot


def build_dispatcher(
    bot: Bot, config: Settings, db: Database, http: HttpClient, runner: TaskRunner
) -> tuple[Dispatcher, Scheduler]:
    """Wire every service and handler. Shared by `main()` and the test-suite."""
    chats = ChatRepository(
        db,
        ChatDefaults(
            city=config.default_city,
            latitude=config.default_latitude,
            longitude=config.default_longitude,
            timezone=config.default_timezone,
        ),
    )
    schedules = ScheduleRepository(db)
    promo_service: PromoService = bot.promo_service  # type: ignore[attr-defined]
    promo_service.bind(SnapshotRepository(db))
    content, weather, rates = build_content_service(config, http, db)
    janitor = MessageJanitor(bot, runner)
    scheduler = Scheduler(bot, chats, schedules, content)

    dp = Dispatcher(
        # Injected into handlers/filters by parameter name.
        config=config,
        chats=chats,
        schedules=schedules,
        content=content,
        weather=weather,
        rates=rates,
        promo_service=promo_service,
        janitor=janitor,
        admins=AdminCache(bot),
        info_cooldown=Cooldown(config.info_command_cooldown),
        welcome=WelcomeService(bot, chats, runner, janitor, config.welcome_batch_delay),
    )
    settings_mw = ChatSettingsMiddleware(chats)
    dp.message.middleware(settings_mw)
    dp.callback_query.middleware(settings_mw)
    dp.chat_member.middleware(settings_mw)
    dp.errors.register(_on_error)
    dp.include_router(build_root_router())
    return dp, scheduler


async def main() -> None:
    config = get_settings()
    logging.basicConfig(
        level=config.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not config.taxi_bot_url:
        logger.warning("TAXI_BOT_URL is empty: no promo footer until the owner sets /promo url")
    if not config.owner_ids:
        logger.warning("OWNER_IDS is empty: nobody can change the promo footer")

    bot = create_bot(config)
    db = Database(config.db_path)
    await db.connect()
    http = HttpClient(config.http_timeout)
    runner = TaskRunner()
    dp, scheduler = build_dispatcher(bot, config, db, http, runner)

    async def on_startup() -> None:
        await _set_commands(bot, PostKind.CRYPTO in dp["content"].kinds)
        scheduler.start()
        runner.spawn(dp["rates"].refresh_loop(), name="rates-refresh")
        me = await bot.me()
        logger.info("Bot @%s started", me.username)

    async def on_shutdown() -> None:
        await scheduler.stop()
        await runner.shutdown()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=ALLOWED_UPDATES)
    finally:
        # Runs even if startup fails, so the aiosqlite thread never keeps the process alive.
        await http.close()
        await db.close()
        await bot.session.close()
        logger.info("Bot stopped")
