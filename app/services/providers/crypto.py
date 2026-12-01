"""Crypto market prices via CoinGecko's public API (no API key)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.db.models import ChatSettings
from app.services.http import DataSourceError, HttpClient, TTLCache

COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price"

_SYMBOLS = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "the-open-network": "TON",
    "tether": "USDT",
    "binancecoin": "BNB",
    "solana": "SOL",
    "ripple": "XRP",
    "toncoin": "TON",
    "dogecoin": "DOGE",
}


@dataclass(frozen=True, slots=True)
class Quote:
    coin_id: str
    usd: float
    change_24h: float | None


def parse_quotes(data: dict[str, Any], coin_ids: list[str]) -> list[Quote]:
    if not isinstance(data, dict):
        raise DataSourceError("Unexpected CoinGecko payload")
    quotes = []
    for coin_id in coin_ids:
        item = data.get(coin_id)
        if not isinstance(item, dict) or "usd" not in item:
            continue
        change = item.get("usd_24h_change")
        quotes.append(Quote(coin_id, float(item["usd"]), None if change is None else float(change)))
    if not quotes:
        raise DataSourceError("CoinGecko payload contained no prices")
    return quotes


def _price(value: float) -> str:
    text = f"{value:,.2f}" if value >= 1 else f"{value:,.4f}"
    return text.replace(",", " ")


def format_quotes(quotes: list[Quote]) -> str:
    lines = ["📈 <b>Kripto bozor narxlari</b>", ""]
    for q in quotes:
        symbol = _SYMBOLS.get(q.coin_id, q.coin_id.upper())
        change = ""
        if q.change_24h is not None:
            arrow = "🟢" if q.change_24h >= 0 else "🔴"
            change = f"  {arrow} {q.change_24h:+.2f}% (24s)"
        lines.append(f"• <b>{symbol}</b>: ${_price(q.usd)}{change}")
    return "\n".join(lines)


class CryptoProvider:
    title = "Kripto narxlari"

    def __init__(self, http: HttpClient, coin_ids: list[str]) -> None:
        self._http = http
        self._coin_ids = coin_ids
        self._cache: TTLCache[list[Quote]] = TTLCache(ttl=5 * 60, max_items=1)

    async def fetch(self) -> list[Quote]:
        async def load() -> list[Quote]:
            data = await self._http.get_json(
                COINGECKO_URL,
                params={
                    "ids": ",".join(self._coin_ids),
                    "vs_currencies": "usd",
                    "include_24hr_change": "true",
                },
            )
            return parse_quotes(data, self._coin_ids)

        return await self._cache.get("prices", load)

    async def render(self, chat: ChatSettings) -> str:
        return format_quotes(await self.fetch())
