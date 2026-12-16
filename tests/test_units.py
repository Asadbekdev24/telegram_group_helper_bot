"""Unit tests for pure helpers, parsers and infrastructure pieces."""

from __future__ import annotations

import asyncio
import copy
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from aiogram.methods import SendMessage

from app.config import Settings
from app.db.database import Database
from app.db.models import Feature, PostKind, Schedule
from app.db.repositories import (
    ChatDefaults,
    ChatRepository,
    ScheduleRepository,
    SnapshotRepository,
)
from app.services.http import DataSourceError, TTLCache
from app.services.promo import PromoFooterMiddleware, build_footer
from app.services.providers.crypto import format_quotes, parse_quotes
from app.services.providers.currency import (
    SOURCE_LINE,
    CurrencyProvider,
    format_rates,
    parse_bank_page,
)
from app.services.providers.weather import format_weather, parse_forecast
from app.services.scheduler import due_stamp
from app.utils import parse_hhmm
from tests.conftest import BANK_RATES, FIXTURES, FakeHttp, bank_page


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("8:00", "08:00"), ("08.30", "08:30"), ("23:59", "23:59"), ("24:00", None), ("8", None)],
)
def test_parse_hhmm(raw: str, expected: str | None) -> None:
    assert parse_hhmm(raw) == expected


def test_weather_parse_and_format() -> None:
    text = format_weather("Toshkent", parse_forecast(FIXTURES["api.open-meteo.com"]))
    assert "+7°C" in text and "Qisman bulutli" in text
    assert "Shamol: 3.2 m/s, janubi-g'arbdan (zarbalari 6 m/s gacha)" in text
    assert "Yomg'ir hozir: yo'q" in text
    assert "Yomg'ir bugun: yo'q (ehtimoli 10%)" in text
    assert "Qor" not in text  # snow is only mentioned when it is expected
    with pytest.raises(DataSourceError):
        parse_forecast({"current": {}})


def _weather_text(
    current: dict | None = None,
    daily: dict | None = None,
    chances: dict[int, int] | None = None,
    rain: dict[int, float] | None = None,
) -> str:
    """`chances` maps hour -> rain probability %, `rain` hour -> mm; other hours are 0."""
    data = copy.deepcopy(FIXTURES["api.open-meteo.com"])
    data["current"].update(current or {})
    data["daily"].update(daily or {})
    if chances is not None:
        data["hourly"]["precipitation_probability"] = [chances.get(h, 0) for h in range(24)]
    if rain is not None:
        hours = [rain.get(h, 0.0) for h in range(24)]
        data["hourly"]["precipitation"] = hours
        data["hourly"]["rain"] = hours
    return format_weather("Beshariq", parse_forecast(data))


def test_weather_says_no_wind_when_calm() -> None:
    text = _weather_text({"wind_speed_10m": 0.2})
    assert "Shamol: yo'q" in text and "m/s" not in text


@pytest.mark.parametrize(
    ("code", "label"), [(61, "kuchsiz"), (63, "o'rtacha"), (65, "kuchli"), (95, "kuchli")]
)
def test_rain_now_is_reported_with_its_strength(code: int, label: str) -> None:
    text = _weather_text(
        {"weather_code": code, "rain": 0.8},
        {"rain_sum": [4.26], "precipitation_probability_max": [90]},
    )
    assert f"Yomg'ir hozir: yog'moqda, {label} (0.8 mm)" in text
    assert "Yomg'ir bugun: jami 4.3 mm (ehtimoli 90%)" in text


def test_measurable_rain_without_a_rain_code_counts_as_light() -> None:
    assert "yog'moqda, kuchsiz (0.3 mm)" in _weather_text({"weather_code": 3, "rain": 0.3})


def test_weather_without_probability_or_rain_is_plain_no() -> None:
    text = _weather_text(daily={"precipitation_probability_max": [0]})
    assert text.endswith("Yomg'ir bugun: yo'q")


def test_weather_mentions_snow_when_it_falls() -> None:
    text = _weather_text({"weather_code": 73, "snowfall": 0.4}, {"snowfall_sum": [2.0]})
    assert "Yomg'ir hozir: yo'q" in text
    assert "Qor: hozir yog'moqda, bugun 2.0 sm kutilmoqda" in text


@pytest.mark.parametrize(
    ("degrees", "expected"),
    [
        (0, "shimoldan"),
        (44, "shimoli-sharqdan"),
        (180, "janubdan"),
        (270, "g'arbdan"),
        (359, "shimoldan"),
    ],
)
def test_wind_direction_names(degrees: float, expected: str) -> None:
    assert expected in _weather_text({"wind_direction_10m": degrees})


RAINY = {15: 75, 16: 85, 17: 90, 18: 95, 19: 80}  # stamps 15:00..19:00 = 14:00-19:00


def test_rainy_hours_are_a_range_with_chance_span_amount_and_strength() -> None:
    text = _weather_text(chances=RAINY, rain={15: 0.4, 16: 1.0, 17: 1.2, 18: 0.9, 19: 0.5})
    assert "⏰ Yomg'ir ehtimoli yuqori soatlar:" in text
    assert "• 14:00–19:00 — ehtimoli 75–95%, taxminan 4.0 mm" in text
    assert "   ↳ 🌦 Kuchsiz yomg'ir: 14:00–19:00" in text
    assert "O'rtacha" not in text and "Kuchli" not in text


def test_strength_is_split_into_light_moderate_and_a_separate_heavy_line() -> None:
    text = _weather_text(chances=RAINY, rain={15: 0.4, 16: 3.0, 17: 9.0, 18: 2.0, 19: 0.3})
    assert "   ↳ 🌦 Kuchsiz yomg'ir: 14:00–15:00, 17:00–19:00" in text
    assert "   ↳ 🌧 O'rtacha yomg'ir: 15:00–16:00" in text
    assert text.endswith("⛈ Kuchli yomg'ir: 16:00–17:00 (soatiga 9.0 mm gacha)")
    assert text.count("Kuchli yomg'ir") == 1  # heavy hours are not repeated under the window


def test_only_heavy_rain_has_no_sublines_in_the_window() -> None:
    text = _weather_text(chances={16: 90, 17: 95}, rain={16: 8.0, 17: 12.5})
    assert "Kuchsiz" not in text and "O'rtacha" not in text
    assert "⛈ Kuchli yomg'ir: 15:00–17:00 (soatiga 12.5 mm gacha)" in text


def test_heavy_rain_is_not_shown_when_the_probability_is_low() -> None:
    assert "Kuchli" not in _weather_text(chances={16: 70, 17: 40}, rain={16: 9.0, 17: 9.0})


def test_steady_probability_is_not_shown_as_a_span() -> None:
    text = _weather_text(chances={15: 99, 16: 99})
    assert "• 14:00–16:00 — ehtimoli 99%, taxminan 0.0 mm" in text


def test_window_amount_and_strength_are_omitted_when_hourly_amounts_are_missing() -> None:
    data = copy.deepcopy(FIXTURES["api.open-meteo.com"])
    data["hourly"]["precipitation_probability"] = [80 if h in (15, 16) else 0 for h in range(24)]
    for key in ("precipitation", "rain", "showers"):
        del data["hourly"][key]
    text = format_weather("Beshariq", parse_forecast(data))
    assert "• 14:00–16:00 — ehtimoli 80%" in text
    assert "taxminan" not in text and "↳" not in text


def test_separate_rainy_spells_are_listed_separately() -> None:
    chances = {3: 71, 4: 75, 15: 85, 16: 95}
    text = _weather_text(chances=chances)  # 10:15: the early spell is already over
    assert "• 02:00–04:00 — ehtimoli 71–75%, taxminan 0.0 mm (o'tib ketgan)" in text
    assert "• 14:00–16:00 — ehtimoli 85–95%, taxminan 0.0 mm\n" in text + "\n"
    assert "Qolgan vaqtda" not in text  # a spell is still ahead
    early = _weather_text({"time": "2026-12-03T01:10"}, chances=chances)
    assert "o'tib ketgan" not in early


def test_probability_of_exactly_seventy_percent_is_not_high() -> None:
    assert "ehtimoli yuqori" not in _weather_text(chances={15: 70, 16: 70})
    assert "ehtimoli yuqori" in _weather_text(chances={15: 71, 16: 71})


def test_rainy_spell_in_progress_is_shown_as_ongoing() -> None:
    text = _weather_text({"time": "2026-12-03T16:30"}, chances=RAINY)
    assert "• 14:00–19:00" in text and "o'tib ketgan" not in text


def test_finished_spell_is_still_listed_and_the_rest_of_the_day_is_called_dry() -> None:
    text = _weather_text({"time": "2026-12-03T19:20"}, chances=RAINY)
    assert "• 14:00–19:00 — ehtimoli 75–95%, taxminan 0.0 mm (o'tib ketgan)" in text
    assert "✅ Qolgan vaqtda yomg'ir ehtimoli past" in text


def test_high_daily_chance_without_hourly_data_says_the_hours_are_unknown() -> None:
    data = copy.deepcopy(FIXTURES["api.open-meteo.com"])
    data["daily"]["precipitation_probability_max"] = [100]
    del data["hourly"]
    text = format_weather("Beshariq", parse_forecast(data))
    assert "⏰ Qaysi soatlarda yog'ishi haqida ma'lumot olinmadi" in text


def test_hours_that_already_passed_are_left_out_of_the_strength_breakdown() -> None:
    rain = {15: 0.4, 16: 3.0, 17: 9.0, 18: 2.0, 19: 0.3}
    text = _weather_text({"time": "2026-12-03T17:30"}, chances=RAINY, rain=rain)
    assert "• 14:00–19:00" in text  # the spell as a whole is still shown
    assert "14:00–15:00" not in text and "15:00–16:00" not in text  # past hours
    assert "⛈ Kuchli yomg'ir: 16:00–17:00" not in text  # that hour is over
    assert "17:00–19:00" in text  # 18:00 and 19:00 stamps (light) remain


def test_missing_hourly_data_is_harmless() -> None:
    data = copy.deepcopy(FIXTURES["api.open-meteo.com"])
    del data["hourly"]
    assert "ehtimoli yuqori" not in format_weather("Beshariq", parse_forecast(data))


def test_snow_day_labels_the_spell_as_precipitation() -> None:
    text = _weather_text({"weather_code": 73}, {"snowfall_sum": [3.0]}, chances=RAINY)
    assert "⏰ Yog'in ehtimoli yuqori soatlar:" in text


def test_parse_bank_page_reads_rows_and_ignores_the_sidebar() -> None:
    quotes = parse_bank_page(bank_page(BANK_RATES["xalq-bank"]))
    assert set(quotes) == {"USD", "RUB", "KZT"}  # the sidebar "Asakabank 12 000" is not a row
    assert (quotes["USD"].buy, quotes["USD"].sell) == (11970.0, 12040.0)
    assert (quotes["KZT"].buy, quotes["KZT"].sell) == (25.5, 26.9)


def test_parse_bank_page_skips_rows_without_numbers() -> None:
    html = bank_page({"USD": ("-", "12 040"), "RUB": ("152", "158")})
    assert set(parse_bank_page(html)) == {"RUB"}
    assert parse_bank_page("<html>nothing here</html>") == {}


def _banks() -> dict:
    return {slug: parse_bank_page(bank_page(r)) for slug, r in BANK_RATES.items()}


def _section(text: str, title: str) -> list[str]:
    """The '• ...' rows listed under the heading that contains `title`."""
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if title in line)
    rows = []
    for line in lines[start + 1 :]:
        if not line.startswith("• "):
            break
        rows.append(line)
    return rows


def test_format_rates_ranks_banks_best_first_in_two_lists_per_currency() -> None:
    order = list(BANK_RATES)  # nbu, xalq-bank, agrobank, asaka-bank, ipoteka-bank, mikrokreditbank
    text = format_rates(_banks(), order, ["USD"], "Beshariq", datetime(2026, 12, 3, 8, 56))
    assert text.startswith("💱 <b>Valyuta kurslari — Beshariq banklari</b>")
    to_bank = _section(text, "Banklarga dollarni sotish bo'yicha eng yaxshi kurslar:")
    from_bank = _section(text, "Banklardan dollarni sotib olish bo'yicha eng yaxshi kurslar:")
    # Selling to a bank: the highest buy rate first; equal rates keep the configured order.
    assert [row.split(":")[0] for row in to_bank] == [
        "• Asakabank", "• Ipoteka bank", "• Xalq banki",
        "• Agrobank", "• Mikrokreditbank", "• Milliy bank",
    ]  # fmt: skip
    assert to_bank[0] == "• Asakabank: <b>12 000</b> so'm"
    assert to_bank[-1] == "• Milliy bank: <b>11 900</b> so'm"
    # Buying from a bank: the lowest sell rate first.
    assert [row.split(":")[0] for row in from_bank] == [
        "• Milliy bank", "• Asakabank", "• Xalq banki",
        "• Ipoteka bank", "• Agrobank", "• Mikrokreditbank",
    ]  # fmt: skip
    assert from_bank[0] == "• Milliy bank: <b>12 000</b> so'm"
    assert from_bank[-1] == "• Mikrokreditbank: <b>12 060</b> so'm"
    assert text.endswith(f"Yangilangan: 03.12.2026 08:56\n{SOURCE_LINE}")


def test_every_rate_is_followed_by_som() -> None:
    text = format_rates(_banks(), list(BANK_RATES), ["USD", "RUB", "KZT"], "Beshariq")
    rows = [line for line in text.split("\n") if line.startswith("• ")]
    assert len(rows) == 6 * 2 * 3
    assert all(re.search(r"<b>[\d ]+(\.\d\d)?</b> so'm$", row) for row in rows)


def test_format_rates_uses_common_decimals_per_currency_and_skips_unknown_things() -> None:
    text = format_rates(
        _banks(), ["xalq-bank", "nbu", "unknown-bank"], ["KZT", "EUR", "USD"], "Beshariq"
    )
    to_bank = _section(text, "Banklarga tengeni sotish")
    from_bank = _section(text, "Banklardan tengeni sotib olish")
    assert to_bank == ["• Xalq banki: <b>25.50</b> so'm", "• Milliy bank: <b>24.00</b> so'm"]
    assert from_bank == ["• Milliy bank: <b>26.00</b> so'm", "• Xalq banki: <b>26.90</b> so'm"]
    assert "Yevro" not in text and "Unknown" not in text
    assert text.index("Qozog'iston tengesi") < text.index("AQSH dollari")  # configured order
    assert "Yangilangan" not in text  # no timestamp when none is given
    assert text.endswith(SOURCE_LINE)  # the source is always named


def test_source_is_a_link_to_bank_uz_named_by_the_site() -> None:
    assert SOURCE_LINE == '📎 Manba: <a href="https://bank.uz/uz/currency">bank.uz</a>'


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


async def test_promo_service_overrides_persist(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from app.db.database import Database
    from app.services.promo import PromoService, PromoSettings

    db = Database(tmp_path / "p.db")
    await db.connect()
    defaults = PromoSettings(True, "Taksi", "https://t.me/x_bot", "Go")
    try:
        svc = PromoService(defaults)
        svc.bind(SnapshotRepository(db))
        assert "t.me/x_bot" in await svc.footer()
        await svc.update(enabled=False)
        assert await svc.footer() == ""
        again = PromoService(defaults)  # simulates a restart
        again.bind(SnapshotRepository(db))
        assert (await again.get()).enabled is False
        await again.reset()
        assert "t.me/x_bot" in await again.footer()
    finally:
        await db.close()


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


class _Clock:
    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


async def _chat(db: Database):  # type: ignore[no-untyped-def]
    chats = ChatRepository(db, ChatDefaults("Toshkent", 41.3, 69.2, "Asia/Tashkent"))
    return await chats.get_or_create(-1, "G")


def _rates_provider(
    db: Database, http: FakeHttp, clock: _Clock, banks: list[str] | None = None
) -> CurrencyProvider:
    return CurrencyProvider(
        http,
        ["USD", "RUB", "KZT"],
        banks or ["nbu", "xalq-bank"],
        "Beshariq",
        SnapshotRepository(db),
        "Asia/Tashkent",
        "08:00",
        now=clock,
        pause_between_banks=0,
    )


async def test_rates_loaded_once_per_day_and_show_update_time(db: Database) -> None:
    http = FakeHttp()
    clock = _Clock(datetime(2026, 12, 2, 3, 30, tzinfo=UTC))  # 08:30 Tashkent
    chat = await _chat(db)
    provider = _rates_provider(db, http, clock)

    first = await provider.render(chat)
    assert "Xalq banki" in first and "11 970" in first
    assert first.endswith(f"Yangilangan: 02.12.2026 08:30\n{SOURCE_LINE}")
    assert len(http.calls) == 2  # one page per bank

    clock.now += timedelta(hours=6)  # same day's slot: no new requests
    assert await provider.render(chat) == first
    assert len(http.calls) == 2

    # A restarted bot reads the saved snapshot instead of loading the pages again.
    restarted = _rates_provider(db, http, clock)
    assert await restarted.render(chat) == first
    assert len(http.calls) == 2

    clock.now = datetime(2026, 12, 3, 3, 1, tzinfo=UTC)  # next day, after 08:00
    await provider.render(chat)
    assert len(http.calls) == 4


async def test_rates_serve_old_snapshot_when_bank_uz_is_down(db: Database) -> None:
    http = FakeHttp()
    clock = _Clock(datetime(2026, 12, 2, 4, 0, tzinfo=UTC))
    chat = await _chat(db)
    provider = _rates_provider(db, http, clock)
    await provider.render(chat)

    http.fail = True
    clock.now = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
    text = await provider.render(chat)  # stale but better than an error
    assert "11 970" in text and text.endswith(f"Yangilangan: 02.12.2026 09:00\n{SOURCE_LINE}")
    calls = len(http.calls)
    await provider.render(chat)  # failure back-off: bank.uz is not hammered
    assert len(http.calls) == calls


async def test_rates_without_any_snapshot_raise_when_bank_uz_is_down(db: Database) -> None:
    http = FakeHttp()
    http.fail = True
    chat = await _chat(db)
    provider = _rates_provider(db, http, _Clock(datetime(2026, 12, 2, 4, 0, tzinfo=UTC)))
    with pytest.raises(DataSourceError):
        await provider.render(chat)


async def test_one_failing_bank_keeps_its_previous_rates(db: Database) -> None:
    http = FakeHttp()
    clock = _Clock(datetime(2026, 12, 2, 4, 0, tzinfo=UTC))
    chat = await _chat(db)
    provider = _rates_provider(db, http, clock)
    await provider.render(chat)

    http.fail_banks = {"nbu"}
    clock.now = datetime(2026, 12, 3, 4, 0, tzinfo=UTC)
    text = await provider.render(chat)
    assert "Milliy bank" in text and "Xalq banki" in text  # nbu kept from yesterday
    assert text.endswith(f"Yangilangan: 03.12.2026 09:00\n{SOURCE_LINE}")


def test_default_banks_are_the_ones_serving_beshariq() -> None:
    settings = Settings(_env_file=None, bot_token="42:TEST")  # type: ignore[call-arg]
    assert settings.rate_banks == [
        "nbu", "xalq-bank", "agrobank", "hamkorbank",
        "invest-finance-bank", "universalbank", "aloqabank",
    ]  # fmt: skip


async def test_banks_added_to_the_config_are_loaded_without_waiting_for_tomorrow(
    db: Database,
) -> None:
    http = FakeHttp()
    clock = _Clock(datetime(2026, 12, 2, 4, 0, tzinfo=UTC))
    chat = await _chat(db)
    one_bank = _rates_provider(db, http, clock, ["nbu"])
    assert "Xalq banki" not in await one_bank.render(chat)
    assert len(http.calls) == 1

    two_banks = _rates_provider(db, http, clock, ["nbu", "xalq-bank"])  # same day, new config
    assert "Xalq banki" in await two_banks.render(chat)
    assert len(http.calls) == 3
    await two_banks.render(chat)
    assert len(http.calls) == 3  # no further requests once the snapshot covers the config


async def test_a_bank_that_cannot_be_loaded_does_not_cause_a_request_per_command(
    db: Database,
) -> None:
    http = FakeHttp()
    clock = _Clock(datetime(2026, 12, 2, 4, 0, tzinfo=UTC))
    chat = await _chat(db)
    provider = _rates_provider(db, http, clock, ["nbu", "no-such-bank"])
    text = await provider.render(chat)
    assert "Milliy bank" in text and "No Such Bank" not in text
    calls = len(http.calls)
    await provider.render(chat)
    await provider.render(chat)
    assert len(http.calls) == calls
