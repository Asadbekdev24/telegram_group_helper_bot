"""Data-access layer. Handlers and services never write SQL directly."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any

import aiosqlite

from app.db.database import Database
from app.db.models import ChatSettings, Feature, PostKind, Schedule

_CHAT_COLUMNS = (
    "chat_id, title, is_active, clean_service, welcome_enabled, info_commands, "
    "scheduled_posts, welcome_text, welcome_ttl, city, latitude, longitude, timezone"
)
_UPDATABLE_CHAT_FIELDS = frozenset(
    {
        "title",
        "is_active",
        "welcome_text",
        "welcome_ttl",
        "city",
        "latitude",
        "longitude",
        "timezone",
        *(f.value for f in Feature),
    }
)


@dataclass(frozen=True, slots=True)
class ChatDefaults:
    city: str
    latitude: float
    longitude: float
    timezone: str


def _row_to_chat(row: aiosqlite.Row) -> ChatSettings:
    return ChatSettings(
        chat_id=row["chat_id"],
        title=row["title"],
        is_active=bool(row["is_active"]),
        clean_service=bool(row["clean_service"]),
        welcome_enabled=bool(row["welcome_enabled"]),
        info_commands=bool(row["info_commands"]),
        scheduled_posts=bool(row["scheduled_posts"]),
        welcome_text=row["welcome_text"],
        welcome_ttl=row["welcome_ttl"],
        city=row["city"],
        latitude=row["latitude"],
        longitude=row["longitude"],
        timezone=row["timezone"],
    )


def _row_to_schedule(row: aiosqlite.Row) -> Schedule:
    return Schedule(
        id=row["id"],
        chat_id=row["chat_id"],
        time=row["time"],
        kind=PostKind(row["kind"]),
        payload=row["payload"],
        last_sent=row["last_sent"],
    )


class ChatRepository:
    """Group settings with a write-through in-memory cache.

    Settings are read on almost every relevant update (each join/leave, each command), but
    change rarely, so caching all of them in memory removes nearly all DB reads. The number
    of groups is small, so the cache is unbounded.
    """

    def __init__(self, db: Database, defaults: ChatDefaults) -> None:
        self._db = db
        self._defaults = defaults
        self._cache: dict[int, ChatSettings] = {}

    async def get(self, chat_id: int) -> ChatSettings | None:
        if chat_id in self._cache:
            return self._cache[chat_id]
        async with self._db.conn.execute(
            f"SELECT {_CHAT_COLUMNS} FROM chats WHERE chat_id = ?", (chat_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        chat = _row_to_chat(row)
        self._cache[chat_id] = chat
        return chat

    async def get_or_create(self, chat_id: int, title: str = "") -> ChatSettings:
        chat = await self.get(chat_id)
        if chat is not None:
            if not chat.is_active or (title and chat.title != title):
                chat = await self.update(chat_id, title=title or chat.title, is_active=True)
            return chat
        d = self._defaults
        await self._db.conn.execute(
            "INSERT OR IGNORE INTO chats (chat_id, title, city, latitude, longitude, timezone) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (chat_id, title, d.city, d.latitude, d.longitude, d.timezone),
        )
        await self._db.conn.commit()
        self._cache.pop(chat_id, None)
        chat = await self.get(chat_id)
        assert chat is not None
        return chat

    async def update(self, chat_id: int, **fields: Any) -> ChatSettings:
        unknown = set(fields) - _UPDATABLE_CHAT_FIELDS
        if unknown:
            raise ValueError(f"Unknown chat fields: {sorted(unknown)}")
        current = await self.get(chat_id)
        if current is None:
            raise LookupError(f"Chat {chat_id} is not registered")
        assignments = ", ".join(f"{name} = ?" for name in fields)
        await self._db.conn.execute(
            f"UPDATE chats SET {assignments} WHERE chat_id = ?", (*fields.values(), chat_id)
        )
        await self._db.conn.commit()
        updated = replace(current, **fields)
        self._cache[chat_id] = updated
        return updated

    async def toggle(self, chat_id: int, feature: Feature) -> ChatSettings:
        chat = await self.get(chat_id)
        if chat is None:
            raise LookupError(f"Chat {chat_id} is not registered")
        return await self.update(chat_id, **{feature.value: not chat.is_enabled(feature)})

    async def migrate_id(self, old_id: int, new_id: int) -> None:
        """A group was upgraded to a supergroup and got a new id. Settings and schedules
        move with it (schedules follow via ON UPDATE CASCADE)."""
        conn = self._db.conn
        # The new id may already have been auto-registered with defaults by an update that
        # arrived before the migration message; the old row holds the real configuration.
        await conn.execute("DELETE FROM chats WHERE chat_id = ?", (new_id,))
        await conn.execute("UPDATE chats SET chat_id = ? WHERE chat_id = ?", (new_id, old_id))
        await conn.commit()
        self._cache.pop(old_id, None)
        self._cache.pop(new_id, None)


class ScheduleRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def add(self, chat_id: int, time: str, kind: PostKind, payload: str | None) -> Schedule:
        async with self._db.conn.execute(
            "INSERT INTO schedules (chat_id, time, kind, payload) VALUES (?, ?, ?, ?) "
            "RETURNING id, chat_id, time, kind, payload, last_sent",
            (chat_id, time, kind.value, payload),
        ) as cur:
            row = await cur.fetchone()
        await self._db.conn.commit()
        assert row is not None
        return _row_to_schedule(row)

    async def list_for_chat(self, chat_id: int) -> list[Schedule]:
        async with self._db.conn.execute(
            "SELECT id, chat_id, time, kind, payload, last_sent FROM schedules "
            "WHERE chat_id = ? ORDER BY time, id",
            (chat_id,),
        ) as cur:
            return [_row_to_schedule(row) for row in await cur.fetchall()]

    async def count_for_chat(self, chat_id: int) -> int:
        async with self._db.conn.execute(
            "SELECT COUNT(*) FROM schedules WHERE chat_id = ?", (chat_id,)
        ) as cur:
            row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def delete(self, chat_id: int, schedule_id: int) -> bool:
        cur = await self._db.conn.execute(
            "DELETE FROM schedules WHERE id = ? AND chat_id = ?", (schedule_id, chat_id)
        )
        await self._db.conn.commit()
        return cur.rowcount > 0

    async def list_due_candidates(self) -> list[tuple[Schedule, str]]:
        """All schedules of active chats with scheduled posts on, with the chat's timezone."""
        async with self._db.conn.execute(
            "SELECT s.id, s.chat_id, s.time, s.kind, s.payload, s.last_sent, c.timezone "
            "FROM schedules s JOIN chats c ON c.chat_id = s.chat_id "
            "WHERE c.is_active = 1 AND c.scheduled_posts = 1"
        ) as cur:
            return [(_row_to_schedule(row), row["timezone"]) for row in await cur.fetchall()]

    async def mark_sent(self, schedule_id: int, stamp: str) -> None:
        await self._db.conn.execute(
            "UPDATE schedules SET last_sent = ? WHERE id = ?", (stamp, schedule_id)
        )
        await self._db.conn.commit()


class SnapshotRepository:
    """Last successfully fetched copy of slow-changing external data (e.g. daily rates)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self, key: str) -> tuple[datetime, str] | None:
        async with self._db.conn.execute(
            "SELECT fetched_at, payload FROM snapshots WHERE key = ?", (key,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return None
        return datetime.fromisoformat(row["fetched_at"]).astimezone(UTC), row["payload"]

    async def save(self, key: str, fetched_at: datetime, payload: str) -> None:
        await self._db.conn.execute(
            "INSERT INTO snapshots (key, fetched_at, payload) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET fetched_at = excluded.fetched_at, "
            "payload = excluded.payload",
            (key, fetched_at.astimezone(UTC).isoformat(), payload),
        )
        await self._db.conn.commit()
