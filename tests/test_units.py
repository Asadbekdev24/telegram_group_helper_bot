"""Unit tests for pure helpers, parsers and infrastructure pieces."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from aiogram.methods import SendMessage

from app.db.database import Database
from app.db.models import Feature, PostKind, Schedule
from app.db.repositories import ChatDefaults, ChatRepository, ScheduleRepository
from app.services.http import DataSourceError, TTLCache
from app.services.promo import PromoFooterMiddleware, build_footer
from app.services.providers.crypto import format_quotes, parse_quotes
from app.services.providers.currency import format_rates, parse_rates
from app.services.providers.weather import format_weather, parse_forecast
from app.services.scheduler import due_stamp
from app.utils import parse_hhmm
from tests.conftest import FIXTURES


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("8:00", "08:00"), ("08.30", "08:30"), ("23:59", "23:59"), ("24:00", None), ("8", None)],
)
def test_parse_hhmm(raw: str, expected: str | None) -> None:
    assert parse_hhmm(raw) == expected


def test_weather_parse_and_format() -> None:
    text = format_weather("Toshkent", parse_forecast(FIXTURES["api.open-meteo.com"]))
    assert "+7°C" in text and "Qisman bulutli" in text and "10%" in text
    with pytest.raises(DataSourceError):
        parse_forecast({"current": {}})


def test_rates_parse_and_format() -> None:
    rates = parse_rates(FIXTURES["nbu.uz"])
    text = format_rates(rates, ["USD", "EUR", "XXX"])
    assert "12 800.00" in text   # buy
    assert "12 900.55" in text   # sell
    assert "Sotib olish" in text
    assert "Sotish" in text
    assert "XXX" not in text
    with pytest.raises(DataSourceError):
        parse_rates([])


def test_crypto_parse_and_format() -> None:
    quotes = parse_quotes(FIXTURES["api.coingecko.com"], ["bitcoin", "missing", "ethereum"])
    text = format_quotes(quotes)
    assert "BTC" in text and "ETH" in text and "🔴" in text
    with pytest.raises(DataSourceError):
        parse_quotes({}, ["bitcoin"])


def test_due_stamp_window_and_dedup() -> None:
    s = Schedule(1, -1, "08:00", PostKind.RATES, None, None)
    now = datetime(2026, 11, 30, 3, 1, 10, tzinfo=UTC)  # 08:01 in Tashkent (UTC+5)
    assert due_stamp(s, "Asia/Tashkent", now) == "2026-11-30 08:00"  # caught up
    s.last_sent = "2026-11-30 08:00"
    assert due_stamp(s, "Asia/Tashkent", now) is None
    late = datetime(2026, 11, 30, 3, 10, tzinfo=UTC)
    assert (
        due_stamp(Schedule(2, -1, "08:00", PostKind.RATES, None, None), "Asia/Tashkent", late)
        is None
    )


async def test_promo_footer_middleware() -> None:
    footer = build_footer("Taksi", "https://t.me/x_bot", "Go")
    mw = PromoFooterMiddleware(footer)

    async def passthrough(bot, method):  # type: ignore[no-untyped-def]
        return method

    method = SendMessage(chat_id=1, text="hello")
    await mw(passthrough, None, method)  # type: ignore[arg-type]
    assert method.text.endswith(footer)
    await mw(passthrough, None, method)  # type: ignore[arg-type]
    assert method.text.count("t.me/x_bot") == 1  # idempotent

    markdown = SendMessage(chat_id=1, text="*md*", parse_mode="MarkdownV2")
    await mw(passthrough, None, markdown)  # type: ignore[arg-type]
    assert markdown.text == "*md*"  # never inject HTML into another parse mode

    long = SendMessage(chat_id=1, text="x" * 4090)
    await mw(passthrough, None, long)  # type: ignore[arg-type]
    assert long.text == "x" * 4090  # would exceed the limit -> sent untouched

    assert build_footer("t", "", "l") == ""  # disabled until the taxi bot exists


async def test_ttl_cache_single_flight() -> None:
    cache: TTLCache[int] = TTLCache(ttl=60)
    calls = 0

    async def loader() -> int:
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return 42

    results = await asyncio.gather(*(cache.get("k", loader) for _ in range(20)))
    assert results == [42] * 20 and calls == 1


@pytest.fixture
async def db(tmp_path: Path):  # type: ignore[no-untyped-def]
    database = Database(tmp_path / "r.db")
    await database.connect()
    yield database
    await database.close()  # always close: a leaked aiosqlite thread hangs the run


async def test_repositories(db: Database, tmp_path: Path) -> None:
    chats = ChatRepository(db, ChatDefaults("Toshkent", 41.3, 69.2, "Asia/Tashkent"))
    schedules = ScheduleRepository(db)

    chat = await chats.get_or_create(-1, "G")
    assert chat.clean_service and chat.timezone == "Asia/Tashkent"
    chat = await chats.toggle(-1, Feature.CLEAN_SERVICE)
    assert not chat.clean_service
    with pytest.raises(ValueError):
        await chats.update(-1, bogus=5)

    s = await schedules.add(-1, "09:00", PostKind.TEXT, "hi")
    assert (await schedules.list_due_candidates())[0][0].id == s.id

    await chats.migrate_id(-1, -1001)
    assert await chats.get(-1) is None
    migrated = await chats.get(-1001)
    assert migrated is not None and not migrated.clean_service
    assert (await schedules.list_for_chat(-1001))[0].payload == "hi"
    await db.close()

    # Re-opening must not re-run migrations, and data persists.
    db2 = Database(tmp_path / "r.db")
    await db2.connect()
    assert await ChatRepository(db2, ChatDefaults("x", 0, 0, "UTC")).get(-1001) is not None
    await db2.close()
