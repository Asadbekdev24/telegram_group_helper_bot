"""Weather via Open-Meteo (free, no API key)."""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any

from app.db.models import ChatSettings
from app.services.http import DataSourceError, HttpClient, TTLCache

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

# WMO weather interpretation codes -> (emoji, Uzbek description)
_WMO: dict[int, tuple[str, str]] = {
    0: ("☀️", "Ochiq osmon"),
    1: ("🌤", "Asosan ochiq"),
    2: ("⛅️", "Qisman bulutli"),
    3: ("☁️", "Bulutli"),
    45: ("🌫", "Tuman"),
    48: ("🌫", "Qirovli tuman"),
    51: ("🌦", "Yengil shivalama"),
    53: ("🌦", "Shivalama"),
    55: ("🌧", "Kuchli shivalama"),
    56: ("🌧", "Muzlovchi shivalama"),
    57: ("🌧", "Muzlovchi shivalama"),
    61: ("🌦", "Yengil yomg'ir"),
    63: ("🌧", "Yomg'ir"),
    65: ("🌧", "Kuchli yomg'ir"),
    66: ("🌧", "Muzlovchi yomg'ir"),
    67: ("🌧", "Kuchli muzlovchi yomg'ir"),
    71: ("🌨", "Yengil qor"),
    73: ("🌨", "Qor"),
    75: ("❄️", "Kuchli qor"),
    77: ("🌨", "Qor donalari"),
    80: ("🌦", "Jala"),
    81: ("🌧", "Kuchli jala"),
    82: ("⛈", "Juda kuchli jala"),
    85: ("🌨", "Qor aralash jala"),
    86: ("❄️", "Kuchli qor aralash jala"),
    95: ("⛈", "Momaqaldiroq"),
    96: ("⛈", "Do'l bilan momaqaldiroq"),
    99: ("⛈", "Kuchli do'l bilan momaqaldiroq"),
}


@dataclass(frozen=True, slots=True)
class Place:
    name: str
    latitude: float
    longitude: float
    timezone: str | None


@dataclass(frozen=True, slots=True)
class Weather:
    temperature: float
    feels_like: float
    humidity: int
    wind_speed: float  # m/s
    code: int
    temp_min: float
    temp_max: float
    precipitation_chance: int | None


def parse_forecast(data: dict[str, Any]) -> Weather:
    try:
        current = data["current"]
        daily = data["daily"]
        chance = daily.get("precipitation_probability_max", [None])[0]
        return Weather(
            temperature=float(current["temperature_2m"]),
            feels_like=float(current["apparent_temperature"]),
            humidity=int(current["relative_humidity_2m"]),
            wind_speed=float(current["wind_speed_10m"]),
            code=int(current["weather_code"]),
            temp_min=float(daily["temperature_2m_min"][0]),
            temp_max=float(daily["temperature_2m_max"][0]),
            precipitation_chance=None if chance is None else int(chance),
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise DataSourceError(f"Unexpected forecast payload: {exc!r}") from exc


def format_weather(city: str, w: Weather) -> str:
    emoji, description = _WMO.get(w.code, ("🌡", "Noma'lum"))
    lines = [
        f"{emoji} <b>{escape(city)}: ob-havo</b>",
        "",
        f"🌡 Hozir: <b>{w.temperature:+.0f}°C</b> (his qilinadi {w.feels_like:+.0f}°C)",
        f"📊 Bugun: {w.temp_min:+.0f}°C … {w.temp_max:+.0f}°C",
        f"☁️ {description}",
        f"💧 Namlik: {w.humidity}%",
        f"💨 Shamol: {w.wind_speed:.1f} m/s",
    ]
    if w.precipitation_chance is not None:
        lines.append(f"☔️ Yog'ingarchilik ehtimoli: {w.precipitation_chance}%")
    return "\n".join(lines)


class WeatherProvider:
    title = "Ob-havo"

    def __init__(self, http: HttpClient) -> None:
        self._http = http
        self._cache: TTLCache[Weather] = TTLCache(ttl=15 * 60)

    async def fetch(self, latitude: float, longitude: float) -> Weather:
        key = (round(latitude, 2), round(longitude, 2))

        async def load() -> Weather:
            data = await self._http.get_json(
                FORECAST_URL,
                params={
                    "latitude": latitude,
                    "longitude": longitude,
                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                    "wind_speed_10m,weather_code",
                    "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                    "wind_speed_unit": "ms",
                    "timezone": "auto",
                    "forecast_days": 1,
                },
            )
            return parse_forecast(data)

        return await self._cache.get(key, load)

    async def render(self, chat: ChatSettings) -> str:
        return format_weather(chat.city, await self.fetch(chat.latitude, chat.longitude))

    async def geocode(self, query: str) -> Place | None:
        data = await self._http.get_json(
            GEOCODING_URL, params={"name": query, "count": 1, "language": "uz", "format": "json"}
        )
        results = (data or {}).get("results") or []
        if not results:
            return None
        top = results[0]
        return Place(
            name=top.get("name", query),
            latitude=float(top["latitude"]),
            longitude=float(top["longitude"]),
            timezone=top.get("timezone"),
        )
