"""Individual buy/sell exchange rates from the National Bank of Uzbekistan (nbu.uz).

Rates are fetched once a day (at `refresh_at` in the bot's timezone), stored in SQLite and
served from that snapshot together with its update time. NBU is not hit per request.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.db.models import ChatSettings
from app.db.repositories import SnapshotRepository
from app.services.http import DataSourceError, HttpClient
from app.utils import parse_hhmm

logger = logging.getLogger(__name__)

NBU_URL = "https://nbu.uz/uz/exchange-rates/json/"
# nbu.uz rejects non-browser clients, so present a browser-like request.
_NBU_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://nbu.uz/uz/jismoniy-shaxslar-valyutalar-kursi",
}
_FETCH_TIMEOUT = 30.0  # nbu.uz can be slow; this runs in the background, not per command
_RETRY_AFTER = 600.0  # seconds to wait after a failed fetch before trying again
_SNAPSHOT_KEY = "nbu_rates"

_FLAGS = {
    "USD": "🇺🇸", "EUR": "🇪🇺", "RUB": "🇷🇺", "KZT": "🇰🇿", "CNY": "🇨🇳", "GBP": "🇬🇧",
    "JPY": "🇯🇵", "TRY": "🇹🇷", "KRW": "🇰🇷", "AED": "🇦🇪", "CHF": "🇨🇭", "KGS": "🇰🇬",
    "TJS": "🇹🇯",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Rate:
    code: str
    title: str
    buy: float  # sotib olish kursi (UZS)
    sell: float  # sotish kursi (UZS)


@dataclass(frozen=True, slots=True)
class Snapshot:
    fetched_at: datetime  # timezone-aware, UTC
    rates: dict[str, Rate]


def parse_rates(data: list[dict[str, Any]]) -> dict[str, Rate]:
    if not isinstance(data, list):
        logger.warning("Unexpected NBU payload type %s: %.300r", type(data).__name__, data)
        raise DataSourceError("Unexpected NBU payload")
    rates: dict[str, Rate] = {}
    for item in data:
        try:
            code = str(item.get("code") or "").upper()
            if not code:
                continue
            buy = item.get("nbu_buy_price")
            sell = item.get("nbu_sell_price")
            if buy is None or sell is None:
                continue
            rates[code] = Rate(
                code=code,
                title=str(item.get("title") or code),
                buy=float(buy),
                sell=float(sell),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not rates:
        logger.warning("NBU payload has no usable rates; first item: %.300r", data[:1])
        raise DataSourceError("NBU payload contained no rates")
    return rates


def _encode(rates: dict[str, Rate]) -> str:
    return json.dumps(
        [{"code": r.code, "title": r.title, "buy": r.buy, "sell": r.sell} for r in rates.values()]
    )


def _decode(payload: str) -> dict[str, Rate]:
    return {
        item["code"]: Rate(item["code"], item["title"], float(item["buy"]), float(item["sell"]))
        for item in json.loads(payload)
    }


def _money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ")


def format_rates(rates: dict[str, Rate], codes: list[str], updated: datetime | None = None) -> str:
    """`updated` must already be in the timezone it should be displayed in."""
    selected = [rates[c] for c in codes if c in rates]
    lines = ["💱 <b>Valyuta kurslari (Milliy bank)</b>", ""]
    for r in selected:
        flag = _FLAGS.get(r.code, "💵")
        lines.append(
            f"{flag} <b>{r.code}</b>\n"
            f"  📥 Sotib olish: <b>{_money(r.buy)}</b> so'm\n"
            f"  📤 Sotish: <b>{_money(r.sell)}</b> so'm"
        )
    if updated is not None:
        lines += ["", f"🕗 Yangilangan: {updated:%d.%m.%Y %H:%M}"]
    return "\n".join(lines)


class CurrencyProvider:
    title = "Valyuta kurslari"

    def __init__(
        self,
        http: HttpClient,
        codes: list[str],
        snapshots: SnapshotRepository,
        timezone: str,
        refresh_at: str = "08:00",
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        hhmm = parse_hhmm(refresh_at)
        if hhmm is None:
            raise ValueError(f"Invalid refresh time: {refresh_at!r}")
        self._hour, self._minute = int(hhmm[:2]), int(hhmm[3:])
        self._http = http
        self._codes = codes
        self._snapshots = snapshots
        self._tz = ZoneInfo(timezone)
        self._now = now
        self._snapshot: Snapshot | None = None
        self._loaded = False
        self._lock = asyncio.Lock()
        self._failed_at: float | None = None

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
        return self._snapshot is not None and self._snapshot.fetched_at >= self._latest_slot(now)

    # -- storage ----------------------------------------------------------------------
    async def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        saved = await self._snapshots.get(_SNAPSHOT_KEY)
        if saved is not None:
            try:
                self._snapshot = Snapshot(saved[0], _decode(saved[1]))
            except (ValueError, KeyError, TypeError):
                logger.warning("Ignoring unreadable saved exchange rates")
        self._loaded = True

    async def refresh(self, respect_backoff: bool = False) -> None:
        """Fetch from NBU unless the snapshot is already current. Raises DataSourceError."""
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
            try:
                data = await self._http.get_json(
                    NBU_URL, headers=_NBU_HEADERS, total_timeout=_FETCH_TIMEOUT
                )
                rates = parse_rates(data)
            except DataSourceError:
                self._failed_at = time.monotonic()
                raise
            await self._snapshots.save(_SNAPSHOT_KEY, now, _encode(rates))
            self._snapshot = Snapshot(now, rates)
            self._failed_at = None
            logger.info("Exchange rates updated (%d currencies)", len(rates))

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
        return format_rates(snap.rates, self._codes, updated)
