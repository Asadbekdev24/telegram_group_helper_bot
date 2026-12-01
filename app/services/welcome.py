"""Welcome messages for new members, batched to stay quiet in busy groups.

In a 10k-member group, joins arrive in bursts (e.g. after an invite link is shared). Sending
one message per join would flood the chat and hit Telegram's ~20 msg/min per-group limit.
Instead, joins are collected for a few seconds and greeted with a single message; the
previous welcome is removed when a new one is posted, so at most one is visible at a time.
"""

from __future__ import annotations

import asyncio
import logging
from html import escape

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import User

from app import texts
from app.db.models import ChatSettings
from app.db.repositories import ChatRepository
from app.services.tasks import MessageJanitor, TaskRunner, safe_delete

logger = logging.getLogger(__name__)

MAX_NAMES = 10


def mention(user: User) -> str:
    return f'<a href="tg://user?id={user.id}">{escape(user.full_name)}</a>'


def render_welcome(template: str | None, users: list[User], group_title: str) -> str:
    """Fill the admin's template. `str.replace` (not `str.format`) so stray braces in
    admin-written text can never raise."""
    shown = users[:MAX_NAMES]
    names = ", ".join(mention(u) for u in shown)
    if len(users) > len(shown):
        names += f" va yana {len(users) - len(shown)} kishi"
    return (
        (template or texts.DEFAULT_WELCOME)
        .replace("{name}", names)
        .replace("{group}", escape(group_title))
    )


class WelcomeService:
    def __init__(
        self,
        bot: Bot,
        chats: ChatRepository,
        runner: TaskRunner,
        janitor: MessageJanitor,
        batch_delay: float,
    ) -> None:
        self._bot = bot
        self._chats = chats
        self._runner = runner
        self._janitor = janitor
        self._delay = batch_delay
        self._pending: dict[int, dict[int, User]] = {}
        self._last_message: dict[int, int] = {}

    def enqueue(self, chat_id: int, user: User) -> None:
        if user.is_bot:
            return
        batch = self._pending.get(chat_id)
        if batch is None:
            self._pending[chat_id] = {user.id: user}
            self._runner.spawn(self._flush_later(chat_id), name=f"welcome-{chat_id}")
        else:
            batch[user.id] = user

    async def _flush_later(self, chat_id: int) -> None:
        await asyncio.sleep(self._delay)
        users = list(self._pending.pop(chat_id, {}).values())
        chat = await self._chats.get(chat_id)
        if not users or chat is None or not chat.welcome_enabled or not chat.is_active:
            return
        await self._send(chat, users)

    async def _send(self, chat: ChatSettings, users: list[User]) -> None:
        text = render_welcome(chat.welcome_text, users, chat.title)
        previous = self._last_message.pop(chat.chat_id, None)
        if previous is not None:
            await safe_delete(self._bot, chat.chat_id, previous)
        try:
            msg = await self._bot.send_message(chat.chat_id, text)
        except TelegramRetryAfter as exc:
            logger.warning(
                "Welcome rate-limited in %s for %ss; skipped", chat.chat_id, exc.retry_after
            )
            return
        except TelegramAPIError as exc:
            logger.warning("Cannot send welcome to %s: %s", chat.chat_id, exc)
            return
        self._last_message[chat.chat_id] = msg.message_id
        self._janitor.delete_later(chat.chat_id, msg.message_id, chat.welcome_ttl)
