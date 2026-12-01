"""Admin-only group configuration: feature toggles, welcome text, city, timezone."""

from __future__ import annotations

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app import texts
from app.db.models import ChatSettings
from app.db.repositories import ChatRepository
from app.filters import IsGroupAdmin
from app.keyboards.settings import SettingsCb, feature_from_value, settings_keyboard
from app.services.http import DataSourceError
from app.services.providers.weather import WeatherProvider
from app.services.tasks import MessageJanitor, reply_and_clean, safe_delete
from app.services.welcome import render_welcome
from app.utils import command_args_html, split_args

router = Router(name="admin_settings")
router.message.filter(F.chat.type.in_({"group", "supergroup"}))

PANEL_TTL = 300.0


def _ttl_label(seconds: int) -> str:
    return texts.TTL_NEVER if seconds <= 0 else texts.TTL_MINUTES.format(minutes=seconds // 60)


def settings_text(chat: ChatSettings) -> str:
    return texts.SETTINGS_TITLE.format(
        city=escape(chat.city), tz=escape(chat.timezone), ttl=_ttl_label(chat.welcome_ttl)
    )


# --- Settings panel -----------------------------------------------------------------------


@router.message(Command("settings"), IsGroupAdmin())
async def settings_panel(
    message: Message, chat_settings: ChatSettings, janitor: MessageJanitor
) -> None:
    await reply_and_clean(
        message,
        settings_text(chat_settings),
        janitor,
        ttl=PANEL_TTL,
        reply_markup=settings_keyboard(chat_settings),
    )


@router.callback_query(
    SettingsCb.filter(F.action == "toggle"), IsGroupAdmin(texts.ADMIN_ONLY_ALERT)
)
async def toggle_feature(
    query: CallbackQuery, callback_data: SettingsCb, chats: ChatRepository
) -> None:
    feature = feature_from_value(callback_data.feature)
    if feature is None or not isinstance(query.message, Message):
        await query.answer()
        return
    chat = await chats.toggle(query.message.chat.id, feature)
    state = "yoqildi ✅" if chat.is_enabled(feature) else "o'chirildi ❌"
    await query.message.edit_text(settings_text(chat), reply_markup=settings_keyboard(chat))
    await query.answer(f"{texts.FEATURE_LABELS[feature]}: {state}")


@router.callback_query(SettingsCb.filter(F.action == "close"), IsGroupAdmin(texts.ADMIN_ONLY_ALERT))
async def close_panel(query: CallbackQuery) -> None:
    if isinstance(query.message, Message):
        await safe_delete(query.bot, query.message.chat.id, query.message.message_id)  # type: ignore[arg-type]
    await query.answer(texts.SETTINGS_CLOSED)


# --- Welcome ------------------------------------------------------------------------------


@router.message(Command("setwelcome"), IsGroupAdmin())
async def set_welcome(
    message: Message, chat_settings: ChatSettings, chats: ChatRepository, janitor: MessageJanitor
) -> None:
    template = command_args_html(message)
    if not template and message.reply_to_message:
        template = (message.reply_to_message.html_text or "").strip()
    if not template:
        await reply_and_clean(message, texts.WELCOME_USAGE, janitor)
        return
    preview_users = [message.from_user] if message.from_user else []
    preview = render_welcome(template, preview_users, chat_settings.title)
    try:
        # Sending the preview doubles as validation: Telegram rejects malformed HTML here,
        # instead of at the next real join.
        await reply_and_clean(message, f"{texts.WELCOME_SET}\n\n{preview}", janitor)
    except TelegramBadRequest as exc:
        await reply_and_clean(
            message, texts.WELCOME_INVALID.format(error=escape(str(exc))), janitor
        )
        return
    await chats.update(message.chat.id, welcome_text=template)


@router.message(Command("welcome"), IsGroupAdmin())
async def show_welcome(
    message: Message, chat_settings: ChatSettings, janitor: MessageJanitor
) -> None:
    users = [message.from_user] if message.from_user else []
    await reply_and_clean(
        message, render_welcome(chat_settings.welcome_text, users, chat_settings.title), janitor
    )


@router.message(Command("resetwelcome"), IsGroupAdmin())
async def reset_welcome(message: Message, chats: ChatRepository, janitor: MessageJanitor) -> None:
    await chats.update(message.chat.id, welcome_text=None)
    await reply_and_clean(message, texts.WELCOME_RESET, janitor)


@router.message(Command("welcomettl"), IsGroupAdmin())
async def set_welcome_ttl(message: Message, chats: ChatRepository, janitor: MessageJanitor) -> None:
    args = split_args(message)
    if len(args) != 1 or not args[0].isdigit() or int(args[0]) > 24 * 60:
        await reply_and_clean(message, texts.WELCOME_TTL_USAGE, janitor)
        return
    seconds = int(args[0]) * 60
    await chats.update(message.chat.id, welcome_ttl=seconds)
    await reply_and_clean(message, texts.WELCOME_TTL_SET.format(value=_ttl_label(seconds)), janitor)


# --- Location -----------------------------------------------------------------------------


def _valid_tz(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return False
    return True


@router.message(Command("setcity"), IsGroupAdmin())
async def set_city(
    message: Message,
    chat_settings: ChatSettings,
    chats: ChatRepository,
    weather: WeatherProvider,
    janitor: MessageJanitor,
) -> None:
    query = " ".join(split_args(message))
    if not query:
        await reply_and_clean(message, texts.CITY_USAGE, janitor)
        return
    try:
        place = await weather.geocode(query)
    except DataSourceError:
        await reply_and_clean(message, texts.SOURCE_UNAVAILABLE, janitor)
        return
    if place is None:
        await reply_and_clean(message, texts.CITY_NOT_FOUND.format(query=escape(query)), janitor)
        return
    fields: dict[str, object] = {
        "city": place.name, "latitude": place.latitude, "longitude": place.longitude,
    }  # fmt: skip
    if place.timezone and place.timezone != chat_settings.timezone and _valid_tz(place.timezone):
        fields["timezone"] = place.timezone
        text = texts.CITY_SET_WITH_TZ.format(city=escape(place.name), tz=escape(place.timezone))
    else:
        text = texts.CITY_SET.format(city=escape(place.name))
    await chats.update(message.chat.id, **fields)
    await reply_and_clean(message, text, janitor)


@router.message(Command("settz"), IsGroupAdmin())
async def set_timezone(message: Message, chats: ChatRepository, janitor: MessageJanitor) -> None:
    args = split_args(message)
    if len(args) != 1:
        await reply_and_clean(message, texts.TZ_USAGE, janitor)
        return
    tz = args[0]
    if not _valid_tz(tz):
        await reply_and_clean(message, texts.TZ_INVALID.format(tz=escape(tz)), janitor)
        return
    await chats.update(message.chat.id, timezone=tz)
    now = datetime.now(ZoneInfo(tz)).strftime("%H:%M")
    await reply_and_clean(message, texts.TZ_SET.format(tz=escape(tz), now=now), janitor)
