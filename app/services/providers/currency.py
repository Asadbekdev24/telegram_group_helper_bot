"""Official exchange rates from the Central Bank of Uzbekistan (cbu.uz, no API key)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.db.models import ChatSettings
from app.services.http import DataSourceError, HttpClient, TTLCache

CBU_URL = "https://cbu.uz/uz/arkhiv-kursov-valyut/json/"

_FLAGS = {
    "USD": "🇺🇸", "EUR": "🇪🇺", "RUB": "🇷🇺", "KZT": "🇰🇿", "CNY": "🇨🇳", "GBP": "🇬🇧",
    "JPY": "🇯🇵", "TRY": "🇹🇷", "KRW": "🇰🇷", "AED": "🇦🇪", "CHF": "🇨🇭", "KGS": "🇰🇬",
    "TJS": "🇹🇯",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Rate:
    code: str
    nominal: int
    rate: float  # UZS per `nominal` units
    diff: float
    date: str


def parse_rates(data: list[dict[str, Any]]) -> dict[str, Rate]:
    if not isinstance(data, list):
        raise DataSourceError("Unexpected CBU payload")
    rates: dict[str, Rate] = {}
    for item in data:
        try:
            code = item["Ccy"].upper()
            rates[code] = Rate(
                code=code,
                nominal=int(item.get("Nominal") or 1),
                rate=float(item["Rate"]),
                diff=float(item.get("Diff") or 0),
                date=str(item.get("Date", "")),
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    if not rates:
        raise DataSourceError("CBU payload contained no rates")
    return rates


def _money(value: float) -> str:
    return f"{value:,.2f}".replace(",", " ")


def format_rates(rates: dict[str, Rate], codes: list[str]) -> str:
    selected = [rates[c] for c in codes if c in rates]
    date = selected[0].date if selected else ""
    lines = [f"💱 <b>Valyuta kurslari</b> (MB, {date})", ""]
    for r in selected:
        arrow = "🔺" if r.diff > 0 else "🔻" if r.diff < 0 else "▫️"
        unit = f"{r.nominal} {r.code}" if r.nominal != 1 else f"1 {r.code}"
        lines.append(
            f"{_FLAGS.get(r.code, '💵')} {unit} = <b>{_money(r.rate)}</b> so'm"
            f" {arrow} {r.diff:+.2f}"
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
            return parse_rates(await self._http.get_json(CBU_URL))

        return await self._cache.get("cbu", load)

    async def render(self, chat: ChatSettings) -> str:
        return format_rates(await self.fetch(), self._codes)
