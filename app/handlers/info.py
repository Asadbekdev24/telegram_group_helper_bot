"""On-demand data commands available to all members: /weather, /rates and (if enabled) /crypto."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from app import texts
from app.config import Settings
from app.db.models import ChatSettings, PostKind
from app.services.cooldown import Cooldown
from app.services.http import DataSourceError
from app.services.providers import ContentService

router = Router(name="info")

_COMMANDS: dict[PostKind, tuple[str, ...]] = {
    PostKind.WEATHER: ("weather", "obhavo"),
    PostKind.RATES: ("rates", "kurs"),
    PostKind.CRYPTO: ("crypto", "kripto"),
}


async def _reply(
    message: Message,
    kind: PostKind,
    content: ContentService,
    info_cooldown: Cooldown,
    config: Settings,
    chat_settings: ChatSettings | None,
) -> None:
    if kind not in content.kinds:  # source switched off (e.g. crypto): act as if it did not exist
        return
    if chat_settings is not None:  # group chat
        if not chat_settings.info_commands:
            return
        # One answer per command per chat per cooldown window; repeats are ignored silently
        # so a busy group can't turn the bot into a spam cannon.
        if not info_cooldown.hit((message.chat.id, kind)):
            return
    chat = chat_settings or _private_defaults(message.chat.id, config)
    try:
        text = await content.render(kind, chat)
    except DataSourceError:
        text = texts.SOURCE_UNAVAILABLE
    await message.answer(text)


def _private_defaults(chat_id: int, s: Settings) -> ChatSettings:
    """Private chats aren't stored; they use the bot-wide default city."""
    return ChatSettings(
        chat_id=chat_id, title="", is_active=True, clean_service=False,
        welcome_enabled=False, info_commands=True, scheduled_posts=False, welcome_text=None,
        welcome_ttl=0, city=s.default_city, latitude=s.default_latitude,
        longitude=s.default_longitude, timezone=s.default_timezone,
    )  # fmt: skip


def _register(kind: PostKind, names: tuple[str, ...]) -> None:
    async def handler(
        message: Message,
        content: ContentService,
        info_cooldown: Cooldown,
        config: Settings,
        chat_settings: ChatSettings | None = None,
    ) -> None:
        await _reply(message, kind, content, info_cooldown, config, chat_settings)

    handler.__name__ = f"{kind.value}_command"
    router.message(Command(*names), F.chat.type.in_({"private", "group", "supergroup"}))(handler)


for _kind, _names in _COMMANDS.items():
    _register(_kind, _names)
