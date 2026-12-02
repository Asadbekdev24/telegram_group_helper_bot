"""SQLite connection management and schema migrations.

A single shared aiosqlite connection is used: SQLite serialises writes anyway, and with WAL
mode reads never block. At this bot's scale (a handful of groups, low write rate) this is
far cheaper than a connection pool or an external database server.
"""

from __future__ import annotations

import logging
from pathlib import Path

import aiosqlite

logger = logging.getLogger(__name__)

# Each entry upgrades the schema by one version. Never edit an applied migration — append.
MIGRATIONS: list[str] = [
    """
    CREATE TABLE chats (
        chat_id          INTEGER PRIMARY KEY,
        title            TEXT    NOT NULL DEFAULT '',
        is_active        INTEGER NOT NULL DEFAULT 1,
        clean_service    INTEGER NOT NULL DEFAULT 1,
        welcome_enabled  INTEGER NOT NULL DEFAULT 1,
        info_commands    INTEGER NOT NULL DEFAULT 1,
        scheduled_posts  INTEGER NOT NULL DEFAULT 1,
        welcome_text     TEXT,
        welcome_ttl      INTEGER NOT NULL DEFAULT 300,
        city             TEXT    NOT NULL,
        latitude         REAL    NOT NULL,
        longitude        REAL    NOT NULL,
        timezone         TEXT    NOT NULL,
        created_at       TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE schedules (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id    INTEGER NOT NULL REFERENCES chats(chat_id) ON DELETE CASCADE ON UPDATE CASCADE,
        time       TEXT    NOT NULL,
        kind       TEXT    NOT NULL,
        payload    TEXT,
        last_sent  TEXT,
        created_at TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX idx_schedules_chat ON schedules(chat_id);
    """,
    """
    CREATE TABLE snapshots (
        key        TEXT PRIMARY KEY,
        fetched_at TEXT NOT NULL,
        payload    TEXT NOT NULL
    );
    """,
]


class Database:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._conn: aiosqlite.Connection | None = None

    @property
    def conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RuntimeError("Database is not connected")
        return self._conn

    async def connect(self) -> None:
        if self._path != Path(":memory:"):
            self._path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.execute("PRAGMA journal_mode=WAL")
        await self._conn.execute("PRAGMA synchronous=NORMAL")
        await self._conn.execute("PRAGMA foreign_keys=ON")
        await self._migrate()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def _migrate(self) -> None:
        async with self.conn.execute("PRAGMA user_version") as cur:
            row = await cur.fetchone()
        current = row[0] if row else 0
        for version, script in enumerate(MIGRATIONS[current:], start=current + 1):
            logger.info("Applying database migration %d", version)
            await self.conn.executescript(
                f"BEGIN;\n{script}\nPRAGMA user_version={version};\nCOMMIT;"
            )
