"""Dispatcher middlewares."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Chat, ChatMemberUpdated, Message, TelegramObject

from app.db.repositories import ChatRepository

_GROUP_TYPES = {"group", "supergroup"}


def _event_chat(event: TelegramObject) -> Chat | None:
    if isinstance(event, Message | ChatMemberUpdated):
        return event.chat
    if isinstance(event, CallbackQuery) and event.message is not None:
        return event.message.chat
    return None


class ChatSettingsMiddleware(BaseMiddleware):
    """Injects `chat_settings` (registering the group on first contact) for group events.

    Registered as an *inner* middleware, so it only runs once a handler's filters have
    matched — ordinary chatter in a busy group never reaches it. Lookups hit the
    repository's in-memory cache, so the cost is a dict access.
    """

    def __init__(self, chats: ChatRepository) -> None:
        self._chats = chats

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        chat = _event_chat(event)
        if chat is not None and chat.type in _GROUP_TYPES:
            data["chat_settings"] = await self._chats.get_or_create(chat.id, chat.title or "")
        return await handler(event, data)
