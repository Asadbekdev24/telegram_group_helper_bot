"""Buy/sell exchange rates of the banks serving the region, taken from bank.uz.

Each bank has its own page on bank.uz with a buy/sell row per currency. The pages are loaded
once a day (at `refresh_at` in the bot's timezone), stored in SQLite and served from that
snapshot together with its update time, so commands never hit bank.uz.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html import escape
from zoneinfo import ZoneInfo

from app.db.models import ChatSettings
from app.db.repositories import SnapshotRepository
from app.services.http import DataSourceError, HttpClient
from app.utils import parse_hhmm

logger = logging.getLogger(__name__)

BANK_PAGE_URL = "https://bank.uz/uz/currency/bank/{slug}"
SOURCE_LINE = '📎 Manba: <a href="https://bank.uz/uz/currency">bank.uz</a>'
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
}
_FETCH_TIMEOUT = 30.0  # runs in the background, not per command
_RETRY_AFTER = 600.0  # seconds to wait after a failed refresh before trying again
_SNAPSHOT_KEY = "bank_rates"

# bank.uz page slug -> display name. Unknown slugs fall back to a title-cased slug.
BANK_NAMES = {
    "nbu": "Milliy bank",
    "xalq-bank": "Xalq banki",
    "agrobank": "Agrobank",
    "asaka-bank": "Asakabank",
    "ipoteka-bank": "Ipoteka bank",
    "mikrokreditbank": "Mikrokreditbank",
    "hamkorbank": "Hamkorbank",
    "invest-finance-bank": "InFinBank",
    "universalbank": "Universalbank",
    "tbc-bank": "TBC Bank",
    "aloqabank": "Aloqabank",
}
CURRENCY_NAMES = {
    "USD": "AQSH dollari",
    "EUR": "Yevro",
    "RUB": "Rossiya rubli",
    "KZT": "Qozog'iston tengesi",
}
CURRENCY_ACCUSATIVE = {"USD": "dollarni", "EUR": "yevroni", "RUB": "rublni", "KZT": "tengeni"}
_FLAGS = {"USD": "🇺🇸", "EUR": "🇪🇺", "RUB": "🇷🇺", "KZT": "🇰🇿"}
# Keyword in the currency name shown by bank.uz (lower-case) -> ISO code.
_NAME_KEYWORDS = (("dollar", "USD"), ("evro", "EUR"), ("rubl", "RUB"), ("tenge", "KZT"))

# One currency row of a bank page: name, then the "Sotib olish" and "Sotish" cells.
_ROW = re.compile(
    r"<span[^>]*>\s*(?P<name>[^<]+?)\s*</span>\s*</a>\s*</div>\s*"
    r"<div[^>]*>\s*<span[^>]*>\s*Sotib olish\s*</span>\s*"
    r"<span[^>]*>\s*(?P<buy>[^<]+?)\s*</span>\s*</div>\s*"
    r"<div[^>]*>\s*<span[^>]*>\s*Sotish\s*</span>\s*"
    r"<span[^>]*>\s*(?P<sell>[^<]+?)\s*</span>"
)


@dataclass(frozen=True, slots=True)
class Quote:
    buy: float  # sotib olish (UZS)
    sell: float  # sotish (UZS)


BankRates = dict[str, dict[str, Quote]]  # bank slug -> currency code -> quote


@dataclass(frozen=True, slots=True)
class Snapshot:
    fetched_at: datetime  # timezone-aware, UTC
    banks: BankRates


def _number(text: str) -> float | None:
    try:
        value = float(re.sub(r"\s+", "", text).replace(",", "."))
    except ValueError:
        return None
    return value if value > 0 else None


def _currency_code(name: str) -> str | None:
    lowered = name.lower()
    return next((code for keyword, code in _NAME_KEYWORDS if keyword in lowered), None)


def parse_bank_page(html: str) -> dict[str, Quote]:
    """Quotes found on one bank page. Rows without usable numbers are skipped."""
    quotes: dict[str, Quote] = {}
    for match in _ROW.finditer(html):
        code = _currency_code(match["name"])
        buy, sell = _number(match["buy"]), _number(match["sell"])
        if code is not None and buy is not None and sell is not None:
            quotes.setdefault(code, Quote(buy, sell))
    return quotes


def _encode(banks: BankRates) -> str:
    return json.dumps(
        {
            slug: {code: [q.buy, q.sell] for code, q in quotes.items()}
            for slug, quotes in banks.items()
        }
    )


def _decode(payload: str) -> BankRates:
    return {
        slug: {code: Quote(float(buy), float(sell)) for code, (buy, sell) in quotes.items()}
        for slug, quotes in json.loads(payload).items()
    }


def _h(text: str) -> str:
    """HTML-escape for Telegram; apostrophes are left alone."""
    return escape(text, quote=False)


def _money(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}".replace(",", " ")


def format_rates(
    banks: BankRates,
    bank_order: list[str],
    codes: list[str],
    region: str,
    updated: datetime | None = None,
) -> str:
    """Per currency, the banks ranked best-first for someone selling to / buying from them.

    `updated` must already be in the timezone it should be displayed in.
    """
    lines = [f"💱 <b>Valyuta kurslari — {_h(region)} banklari</b>"]
    for code in codes:
        quotes = [
            (BANK_NAMES.get(slug, slug.replace("-", " ").title()), q)
            for slug in bank_order
            if (q := banks.get(slug, {}).get(code)) is not None
        ]
        if not quotes:
            continue
        decimals = 2 if any(v != int(v) for _, q in quotes for v in (q.buy, q.sell)) else 0
        noun = CURRENCY_ACCUSATIVE.get(code, code)
        # Best for the customer: the bank pays the most / charges the least. Ties keep the
        # configured order because sorted() is stable.
        to_bank = sorted(quotes, key=lambda item: -item[1].buy)
        from_bank = sorted(quotes, key=lambda item: item[1].sell)
        lines += [
            "",
            f"{_FLAGS.get(code, '💵')} <b>{_h(CURRENCY_NAMES.get(code, code))}</b>",
            "",
            f"📤 <b>Banklarga {noun} sotish bo'yicha eng yaxshi kurslar:</b>",
            *(f"• {_h(n)}: <b>{_money(q.buy, decimals)}</b> so'm" for n, q in to_bank),
            "",
            f"📥 <b>Banklardan {noun} sotib olish bo'yicha eng yaxshi kurslar:</b>",
            *(f"• {_h(n)}: <b>{_money(q.sell, decimals)}</b> so'm" for n, q in from_bank),
        ]
    lines.append("")
    if updated is not None:
        lines.append(f"🕗 Yangilangan: {updated:%d.%m.%Y %H:%M}")
    lines.append(SOURCE_LINE)
    return "\n".join(lines)


class CurrencyProvider:
    title = "Valyuta kurslari"

    def __init__(
        self,
        http: HttpClient,
        codes: list[str],
        banks: list[str],
        region: str,
        snapshots: SnapshotRepository,
        timezone: str,
        refresh_at: str = "08:00",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        pause_between_banks: float = 0.5,
    ) -> None:
        hhmm = parse_hhmm(refresh_at)
        if hhmm is None:
            raise ValueError(f"Invalid refresh time: {refresh_at!r}")
        self._hour, self._minute = int(hhmm[:2]), int(hhmm[3:])
        self._http = http
        self._codes = codes
        self._banks = banks
        self._region = region
        self._snapshots = snapshots
        self._tz = ZoneInfo(timezone)
        self._now = now
        self._pause = pause_between_banks
        self._snapshot: Snapshot | None = None
        self._loaded = False
        self._lock = asyncio.Lock()
        self._failed_at: float | None = None
        self._banks_changed = False  # the saved snapshot lacks some configured bank

    # -- schedule ---------------------------------------------------------------------
    def _latest_slot(self, now: datetime) -> datetime:
        local = now.astimezone(self._tz)
        slot = local.replace(hour=self._hour, minute=self._minute, second=0, microsecond=0)
        if slot > local:
            slot -= timedelta(days=1)
        return slot

    def _next_slot(self, now: datetime) -> datetime:
        return self._latest_slot(now) + timedelta(days=1)

    def _is_fresh(self, now: datetime) -> bool:
        return (
            self._snapshot is not None
            and not self._banks_changed
            and self._snapshot.fetched_at >= self._latest_slot(now)
        )

    # -- storage ----------------------------------------------------------------------
    async def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        saved = await self._snapshots.get(_SNAPSHOT_KEY)
        if saved is not None:
            try:
                self._snapshot = Snapshot(saved[0], _decode(saved[1]))
                # RATE_BANKS was edited since the snapshot was taken: load the new banks now
                # instead of waiting for tomorrow's refresh.
                self._banks_changed = not set(self._banks) <= set(self._snapshot.banks)
            except (ValueError, KeyError, TypeError):
                logger.warning("Ignoring unreadable saved exchange rates")
        self._loaded = True

    async def _fetch_banks(self) -> BankRates:
        """Load every configured bank page. Banks that fail are left out (and logged)."""
        fetched: BankRates = {}
        for index, slug in enumerate(self._banks):
            if index:
                await asyncio.sleep(self._pause)  # be polite to bank.uz
            try:
                html = await self._http.get_text(
                    BANK_PAGE_URL.format(slug=slug),
                    headers=_HEADERS,
                    total_timeout=_FETCH_TIMEOUT,
                )
            except DataSourceError:
                continue
            quotes = parse_bank_page(html)
            if quotes:
                fetched[slug] = quotes
            else:
                logger.warning("No exchange rates found on the bank.uz page for %s", slug)
        return fetched

    async def refresh(self, respect_backoff: bool = False) -> None:
        """Reload the bank pages unless the snapshot is already current.

        Raises DataSourceError when no bank could be loaded. A bank that fails while others
        succeed keeps its previously saved rates.
        """
        async with self._lock:
            now = self._now()
            if self._is_fresh(now):
                return
            if (
                respect_backoff
                and self._failed_at is not None
                and time.monotonic() - self._failed_at < _RETRY_AFTER
            ):
                return
            fetched = await self._fetch_banks()
            if not fetched:
                self._failed_at = time.monotonic()
                raise DataSourceError("No bank rates could be loaded")
            missing = [slug for slug in self._banks if slug not in fetched]
            if missing:
                logger.warning("Keeping previous rates for banks: %s", ", ".join(missing))
            previous = self._snapshot.banks if self._snapshot else {}
            banks = {
                slug: fetched.get(slug) or previous[slug]
                for slug in self._banks
                if slug in fetched or slug in previous
            }
            await self._snapshots.save(_SNAPSHOT_KEY, now, _encode(banks))
            self._snapshot = Snapshot(now, banks)
            self._banks_changed = False
            self._failed_at = None
            logger.info("Bank rates updated (%d of %d banks)", len(fetched), len(self._banks))

    async def current(self) -> Snapshot:
        await self._ensure_loaded()
        if not self._is_fresh(self._now()):
            try:
                await self.refresh(respect_backoff=True)
            except DataSourceError:
                if self._snapshot is None:
                    raise
        if self._snapshot is None:
            raise DataSourceError("No exchange rates available yet")
        return self._snapshot

    async def refresh_loop(self) -> None:
        """Keeps the snapshot current: once at startup if stale, then every day at the slot."""
        await self._ensure_loaded()
        while True:
            if not self._is_fresh(self._now()):
                try:
                    await self.refresh()
                except DataSourceError:
                    await asyncio.sleep(_RETRY_AFTER)
                    continue
            now = self._now()
            await asyncio.sleep(max((self._next_slot(now) - now).total_seconds(), 1) + 1)

    async def render(self, chat: ChatSettings) -> str:
        snap = await self.current()
        updated = snap.fetched_at.astimezone(ZoneInfo(chat.timezone))
        return format_rates(snap.banks, self._banks, self._codes, self._region, updated)
