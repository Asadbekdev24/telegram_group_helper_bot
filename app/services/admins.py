"""Cached group-admin lookups.

Calling `getChatMember` on every admin command or button press is wasteful; instead the
full admin list is fetched once per group and cached. The cache is invalidated when the bot
sees an admin promotion/demotion (see `handlers.members`).
"""

from __future__ import annotations

import logging
import time

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError

logger = logging.getLogger(__name__)


class AdminCache:
    def __init__(self, bot: Bot, ttl: float = 600) -> None:
        self._bot = bot
        self._ttl = ttl
        self._cache: dict[int, tuple[float, frozenset[int]]] = {}

    async def admin_ids(self, chat_id: int) -> frozenset[int]:
        item = self._cache.get(chat_id)
        if item is not None and item[0] > time.monotonic():
            return item[1]
        try:
            admins = await self._bot.get_chat_administrators(chat_id)
        except TelegramAPIError as exc:
            logger.warning("Cannot fetch admins of %s: %s", chat_id, exc)
            return item[1] if item else frozenset()
        ids = frozenset(member.user.id for member in admins)
        self._cache[chat_id] = (time.monotonic() + self._ttl, ids)
        return ids

    async def is_admin(self, chat_id: int, user_id: int) -> bool:
        return user_id in await self.admin_ids(chat_id)

    def invalidate(self, chat_id: int) -> None:
        self._cache.pop(chat_id, None)
