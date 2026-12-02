"""Individual buy/sell exchange rates from the National Bank of Uzbekistan (nbu.uz)."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.db.models import ChatSettings
from app.services.http import DataSourceError, HttpClient, TTLCache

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


def _money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ")


def format_rates(rates: dict[str, Rate], codes: list[str]) -> str:
    selected = [rates[c] for c in codes if c in rates]
    lines = ["💱 <b>Valyuta kurslari (Milliy bank)</b>", ""]
    for r in selected:
        flag = _FLAGS.get(r.code, "💵")
        lines.append(
            f"{flag} <b>{r.code}</b>\n"
            f"  📥 Sotib olish: <b>{_money(r.buy)}</b> so'm\n"
            f"  📤 Sotish: <b>{_money(r.sell)}</b> so'm"
        )
    return "\n".join(lines)


class CurrencyProvider:
    title = "Valyuta kurslari"

    def __init__(self, http: HttpClient, codes: list[str]) -> None:
        self._http = http
        self._codes = codes
        self._cache: TTLCache[dict[str, Rate]] = TTLCache(ttl=30 * 60, max_items=1)

    async def fetch(self) -> dict[str, Rate]:
        async def load() -> dict[str, Rate]:
            return parse_rates(await self._http.get_json(NBU_URL, headers=_NBU_HEADERS))

        return await self._cache.get("nbu", load)

    async def render(self, chat: ChatSettings) -> str:
        return format_rates(await self.fetch(), self._codes)
