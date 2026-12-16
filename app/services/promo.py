"""Taxi-bot promotion footer.

Implemented as an aiogram *request* middleware so it is applied in exactly one place to
every text message and caption the bot sends or edits. No handler can forget it, and
changing the promo copy is a config change, not a code change.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from html import escape

from aiogram import Bot
from aiogram.client.default import Default
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.enums import ParseMode
from aiogram.methods import (
    EditMessageCaption,
    EditMessageText,
    SendAnimation,
    SendMessage,
    SendPhoto,
    SendVideo,
    TelegramMethod,
)
from aiogram.methods.base import Response, TelegramType

from app.db.repositories import SnapshotRepository

logger = logging.getLogger(__name__)

TEXT_LIMIT = 4096
CAPTION_LIMIT = 1024

_TEXT_METHODS = (SendMessage, EditMessageText)
_CAPTION_METHODS = (SendPhoto, SendVideo, SendAnimation, EditMessageCaption)


def build_footer(text: str, url: str, link_text: str) -> str:
    """Return the HTML footer, or an empty string when no taxi-bot URL is configured."""
    if not url:
        return ""
    link = f'<a href="{escape(url, quote=True)}">{escape(link_text)}</a>'
    return f"\n\n➖➖➖➖➖➖\n{escape(text)}\n👉 {link}"


@dataclass(frozen=True, slots=True)
class PromoSettings:
    enabled: bool
    text: str
    url: str
    link_text: str

    def footer(self) -> str:
        return build_footer(self.text, self.url, self.link_text) if self.enabled else ""


class PromoService:
    """The live promo footer: .env supplies the defaults, the owner's /promo overrides them.

    Overrides live in SQLite, so they survive restarts and are loaded lazily on first use.
    """

    KEY = "promo"

    def __init__(self, defaults: PromoSettings) -> None:
        self._snapshots: SnapshotRepository | None = None
        self._defaults = defaults
        self._current: PromoSettings | None = None

    def bind(self, snapshots: SnapshotRepository) -> None:
        """Attach the database once it is open (the bot is created before the database)."""
        self._snapshots = snapshots
        self._current = None

    @property
    def defaults(self) -> PromoSettings:
        return self._defaults

    async def get(self) -> PromoSettings:
        if self._current is None:
            self._current = await self._load()
        return self._current

    async def update(self, **changes: object) -> PromoSettings:
        new = replace(await self.get(), **changes)  # type: ignore[arg-type]
        if self._snapshots is not None:
            await self._snapshots.save(self.KEY, datetime.now(UTC), json.dumps(asdict(new)))
        self._current = new
        return new

    async def reset(self) -> PromoSettings:
        if self._snapshots is not None:
            await self._snapshots.save(self.KEY, datetime.now(UTC), "{}")
        self._current = self._defaults
        return self._defaults

    async def footer(self) -> str:
        return (await self.get()).footer()

    async def _load(self) -> PromoSettings:
        saved = await self._snapshots.get(self.KEY) if self._snapshots else None
        if saved is None:
            return self._defaults
        try:
            data = json.loads(saved[1])
            return replace(
                self._defaults, **{k: v for k, v in data.items() if k in asdict(self._defaults)}
            )
        except (ValueError, TypeError):
            logger.warning("Ignoring unreadable saved promo settings")
            return self._defaults


class PromoFooterMiddleware(BaseRequestMiddleware):
    """`footer_html` is a fixed string, or a PromoService whose value the owner can change."""

    def __init__(self, footer_html: str | PromoService) -> None:
        self._source = footer_html

    @staticmethod
    def _is_html(method: TelegramMethod[TelegramType]) -> bool:
        # Default(...) resolves to the bot-wide HTML parse mode configured in app.main.
        parse_mode = getattr(method, "parse_mode", None)
        return isinstance(parse_mode, Default) or parse_mode == ParseMode.HTML

    @staticmethod
    def _append(body: str | None, limit: int, footer: str) -> str | None:
        if body is None or footer in body:
            return body
        if len(body) + len(footer) > limit:
            logger.debug("Message too long for promo footer; sent without it")
            return body
        return body + footer

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        source = self._source
        footer = source if isinstance(source, str) else await source.footer()
        if footer and self._is_html(method):
            if isinstance(method, _TEXT_METHODS):
                method.text = self._append(method.text, TEXT_LIMIT, footer)  # type: ignore[assignment]
            elif isinstance(method, _CAPTION_METHODS) and method.caption:
                method.caption = self._append(method.caption, CAPTION_LIMIT, footer)
        return await make_request(bot, method)
