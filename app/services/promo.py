"""Taxi-bot promotion footer.

Implemented as an aiogram *request* middleware so it is applied in exactly one place to
every text message and caption the bot sends or edits. No handler can forget it, and
changing the promo copy is a config change, not a code change.
"""

from __future__ import annotations

import logging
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


class PromoFooterMiddleware(BaseRequestMiddleware):
    def __init__(self, footer_html: str) -> None:
        self._footer = footer_html

    @staticmethod
    def _is_html(method: TelegramMethod[TelegramType]) -> bool:
        # Default(...) resolves to the bot-wide HTML parse mode configured in app.main.
        parse_mode = getattr(method, "parse_mode", None)
        return isinstance(parse_mode, Default) or parse_mode == ParseMode.HTML

    def _append(self, body: str | None, limit: int) -> str | None:
        if body is None or self._footer in body:
            return body
        if len(body) + len(self._footer) > limit:
            logger.debug("Message too long for promo footer; sent without it")
            return body
        return body + self._footer

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        if self._footer and self._is_html(method):
            if isinstance(method, _TEXT_METHODS):
                method.text = self._append(method.text, TEXT_LIMIT)  # type: ignore[assignment]
            elif isinstance(method, _CAPTION_METHODS) and method.caption:
                method.caption = self._append(method.caption, CAPTION_LIMIT)
        return await make_request(bot, method)
