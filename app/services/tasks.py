"""Background-task helpers: delayed message deletion and fire-and-forget tasks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message

logger = logging.getLogger(__name__)


class TaskRunner:
    """Keeps strong references to background tasks so they are not garbage-collected
    mid-flight, and cancels them all on shutdown."""

    def __init__(self) -> None:
        self._tasks: set[asyncio.Task[Any]] = set()

    def spawn(self, coro: Coroutine[Any, Any, Any], name: str | None = None) -> asyncio.Task[Any]:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("Background task %s failed", task.get_name(), exc_info=task.exception())

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


async def safe_delete(bot: Bot, chat_id: int, message_id: int) -> bool:
    try:
        return await bot.delete_message(chat_id, message_id)
    except TelegramAPIError as exc:
        logger.debug("Could not delete %s/%s: %s", chat_id, message_id, exc)
        return False


class MessageJanitor:
    """Deletes bot messages after a delay (welcome notes, short-lived replies)."""

    def __init__(self, bot: Bot, runner: TaskRunner) -> None:
        self._bot = bot
        self._runner = runner

    def delete_later(self, chat_id: int, message_id: int, delay: float) -> None:
        if delay <= 0:
            return
        self._runner.spawn(self._delete_after(chat_id, message_id, delay), name="delete-later")

    async def _delete_after(self, chat_id: int, message_id: int, delay: float) -> None:
        await asyncio.sleep(delay)
        await safe_delete(self._bot, chat_id, message_id)


ADMIN_REPLY_TTL = 120.0


async def reply_and_clean(
    message: Message,
    text: str,
    janitor: MessageJanitor,
    ttl: float = ADMIN_REPLY_TTL,
    **kwargs: Any,
) -> Message:
    """Reply to an admin command, then remove both the command and the reply after `ttl`
    seconds, so configuration chatter doesn't pile up in the group."""
    reply = await message.answer(text, **kwargs)
    if message.chat.type != "private":
        janitor.delete_later(message.chat.id, message.message_id, ttl)
        janitor.delete_later(reply.chat.id, reply.message_id, ttl)
    return reply
