"""Minute-resolution scheduler for daily posts.

Deliberately dependency-free: one coroutine wakes at the start of each minute, loads the
(small) set of schedules, and fires those whose local time matches. Schedules live in
SQLite, so nothing needs re-registering after a restart. `last_sent` de-duplicates sends if
the process restarts within the same minute, and a short catch-up window covers a late
wake-up (e.g. after a slow tick or the event loop being briefly blocked).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

from app.db.models import Schedule
from app.db.repositories import ChatRepository, ScheduleRepository
from app.services.http import DataSourceError
from app.services.providers import ContentService

logger = logging.getLogger(__name__)

CATCH_UP_MINUTES = 3
SEND_INTERVAL = 0.05  # stay well below Telegram's ~30 msg/s global limit


def due_stamp(schedule: Schedule, tz_name: str, now_utc: datetime) -> str | None:
    """Return the local "YYYY-MM-DD HH:MM" stamp if `schedule` is due within the catch-up
    window ending at `now_utc` and has not been sent for that slot yet."""
    local_now = now_utc.astimezone(ZoneInfo(tz_name))
    for back in range(CATCH_UP_MINUTES):
        moment = local_now - timedelta(minutes=back)
        if moment.strftime("%H:%M") == schedule.time:
            stamp = moment.strftime("%Y-%m-%d %H:%M")
            return None if schedule.last_sent == stamp else stamp
    return None


class Scheduler:
    def __init__(
        self,
        bot: Bot,
        chats: ChatRepository,
        schedules: ScheduleRepository,
        content: ContentService,
    ) -> None:
        self._bot = bot
        self._chats = chats
        self._schedules = schedules
        self._content = content
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="scheduler")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None

    async def _run(self) -> None:
        logger.info("Scheduler started")
        while True:
            now = datetime.now(UTC)
            next_minute = (now + timedelta(minutes=1)).replace(second=0, microsecond=0)
            await asyncio.sleep((next_minute - now).total_seconds() + 0.5)
            try:
                await self.tick(datetime.now(UTC))
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Scheduler tick failed")

    async def tick(self, now_utc: datetime) -> int:
        """Send every due post. Returns the number of posts delivered."""
        sent = 0
        for schedule, tz_name in await self._schedules.list_due_candidates():
            stamp = due_stamp(schedule, tz_name, now_utc)
            if stamp is None:
                continue
            # Mark first: a failing source or chat must not be retried every minute.
            await self._schedules.mark_sent(schedule.id, stamp)
            if await self._deliver(schedule):
                sent += 1
            await asyncio.sleep(SEND_INTERVAL)
        return sent

    async def _deliver(self, schedule: Schedule) -> bool:
        chat = await self._chats.get(schedule.chat_id)
        if chat is None:
            return False
        try:
            text = await self._content.render(schedule.kind, chat, schedule.payload)
        except DataSourceError as exc:
            logger.warning("Schedule #%s skipped, source unavailable: %s", schedule.id, exc)
            return False
        for attempt in range(2):
            try:
                await self._bot.send_message(chat.chat_id, text)
                return True
            except TelegramRetryAfter as exc:
                if attempt:
                    break
                await asyncio.sleep(exc.retry_after)
            except TelegramForbiddenError:
                logger.info("Bot was removed from %s; deactivating chat", chat.chat_id)
                await self._chats.update(chat.chat_id, is_active=False)
                return False
            except TelegramBadRequest as exc:
                if "chat not found" in str(exc).lower():
                    await self._chats.update(chat.chat_id, is_active=False)
                logger.warning("Schedule #%s failed: %s", schedule.id, exc)
                return False
            except TelegramAPIError as exc:
                logger.warning("Schedule #%s failed: %s", schedule.id, exc)
                return False
        return False
