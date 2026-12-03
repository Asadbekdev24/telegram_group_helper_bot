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
class RainWindow:
    start_hour: int  # local hour the window starts at
    end_hour: int  # local hour the window ends at
    min_chance: int  # lowest rain probability inside the window, %
    max_chance: int  # highest rain probability inside the window, %
    amount: float | None  # mm expected inside the window, None if the data is missing


@dataclass(frozen=True, slots=True)
class Weather:
    temperature: float
    feels_like: float
    humidity: int
    wind_speed: float  # m/s
    wind_direction: float | None  # degrees the wind blows FROM
    wind_gusts: float | None  # m/s
    code: int
    temp_min: float
    temp_max: float
    precipitation_chance: int | None
    rain_now: float  # mm, rain + showers right now
    rain_today: float  # mm expected over the whole day
    snow_now: float  # cm
    snow_today: float  # cm
    rain_windows: tuple[RainWindow, ...] = ()


_RAIN_CODES = frozenset({51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99})
_SNOW_CODES = frozenset({71, 73, 75, 77, 85, 86})
_CALM_BELOW = 0.5  # m/s: lighter than this counts as "no wind"
_HIGH_CHANCE = 50  # % : hours with a rain probability above this are listed
# Direction the wind blows from, in 45-degree sectors starting at north.
_DIRECTIONS = (
    "shimoldan", "shimoli-sharqdan", "sharqdan", "janubi-sharqdan",
    "janubdan", "janubi-g'arbdan", "g'arbdan", "shimoli-g'arbdan",
)  # fmt: skip


def _amount(value: object) -> float:
    return float(value) if value is not None else 0.0


def _first(daily: dict[str, Any], key: str) -> Any:
    values = daily.get(key) or [None]
    return values[0]


def _hour_of(stamp: object) -> int | None:
    """Hour from an Open-Meteo local timestamp like '2026-12-03T14:00'."""
    try:
        return int(str(stamp)[11:13])
    except ValueError:
        return None


def _rain_windows(data: dict[str, Any]) -> tuple[RainWindow, ...]:
    """Runs of consecutive hours with rain probability above `_HIGH_CHANCE`, still ahead.

    Open-Meteo's hourly probability at HH:00 covers the hour *before* it, so a run of
    stamps 15:00..19:00 is the interval 14:00-19:00.
    """
    hourly = data.get("hourly") or {}
    stamps = hourly.get("time") or []
    chances = hourly.get("precipitation_probability") or []
    amounts = hourly.get("precipitation") or []
    now_hour = _hour_of(data["current"].get("time"))
    now_minutes = None
    if now_hour is not None:
        now_minutes = now_hour * 60 + int(str(data["current"]["time"])[14:16] or 0)

    windows: list[RainWindow] = []
    run: list[tuple[int, int, float | None]] = []  # (hour, chance %, mm)

    def close_run() -> None:
        if run:
            start, end = max(run[0][0] - 1, 0), run[-1][0]
            ahead = now_minutes is None or now_minutes < end * 60
            if end > start and ahead:
                chance_values = [chance for _, chance, _ in run]
                mm = [amount for _, _, amount in run]
                total = None if any(a is None for a in mm) else sum(a for a in mm if a is not None)
                windows.append(
                    RainWindow(start, end, min(chance_values), max(chance_values), total)
                )
            run.clear()

    for index, (stamp, chance) in enumerate(zip(stamps, chances, strict=False)):
        hour = _hour_of(stamp)
        if hour is not None and chance is not None and chance > _HIGH_CHANCE:
            amount = amounts[index] if index < len(amounts) else None
            run.append((hour, int(chance), None if amount is None else float(amount)))
        else:
            close_run()
    close_run()
    return tuple(windows)


def parse_forecast(data: dict[str, Any]) -> Weather:
    try:
        current = data["current"]
        daily = data["daily"]
        chance = _first(daily, "precipitation_probability_max")
        direction = current.get("wind_direction_10m")
        gusts = current.get("wind_gusts_10m")
        return Weather(
            temperature=float(current["temperature_2m"]),
            feels_like=float(current["apparent_temperature"]),
            humidity=int(current["relative_humidity_2m"]),
            wind_speed=float(current["wind_speed_10m"]),
            wind_direction=None if direction is None else float(direction),
            wind_gusts=None if gusts is None else float(gusts),
            code=int(current["weather_code"]),
            temp_min=float(daily["temperature_2m_min"][0]),
            temp_max=float(daily["temperature_2m_max"][0]),
            precipitation_chance=None if chance is None else int(chance),
            rain_now=_amount(current.get("rain")) + _amount(current.get("showers")),
            rain_today=_amount(_first(daily, "rain_sum")) + _amount(_first(daily, "showers_sum")),
            snow_now=_amount(current.get("snowfall")),
            snow_today=_amount(_first(daily, "snowfall_sum")),
            rain_windows=_rain_windows(data),
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise DataSourceError(f"Unexpected forecast payload: {exc!r}") from exc


def _direction(degrees: float) -> str:
    return _DIRECTIONS[int((degrees % 360 + 22.5) // 45) % 8]


def _wind_line(w: Weather) -> str:
    if w.wind_speed < _CALM_BELOW:
        return "💨 Shamol: yo'q"
    text = f"💨 Shamol: {w.wind_speed:.1f} m/s"
    if w.wind_direction is not None:
        text += f", {_direction(w.wind_direction)}"
    if w.wind_gusts is not None and w.wind_gusts - w.wind_speed >= 2:
        text += f" (zarbalari {w.wind_gusts:.0f} m/s gacha)"
    return text


def _window_line(win: RainWindow) -> str:
    if win.min_chance == win.max_chance:
        chance = f"{win.max_chance}%"
    else:
        chance = f"{win.min_chance}–{win.max_chance}%"
    text = f"• {win.start_hour:02d}:00–{win.end_hour:02d}:00 — ehtimoli {chance}"
    if win.amount is not None:
        text += f", taxminan {win.amount:.1f} mm"
    return text


def _rain_lines(w: Weather) -> list[str]:
    raining = w.rain_now > 0 or w.code in _RAIN_CODES
    now = "yo'q"
    if raining:
        now = "yog'moqda" + (f" ({w.rain_now:.1f} mm)" if w.rain_now > 0 else "")
    today = f"{w.rain_today:.1f} mm kutilmoqda" if w.rain_today > 0 else "yo'q"
    if w.precipitation_chance:
        today += f" (ehtimoli {w.precipitation_chance}%)"
    lines = [f"🌧 Yomg'ir hozir: {now}", f"☔️ Yomg'ir bugun: {today}"]
    if w.rain_windows:
        kind = "Yog'in" if w.snow_today > 0 else "Yomg'ir"
        lines.append(f"⏰ {kind} ehtimoli yuqori soatlar:")
        lines += [_window_line(win) for win in w.rain_windows]
    return lines


def _snow_line(w: Weather) -> str | None:
    snowing = w.snow_now > 0 or w.code in _SNOW_CODES
    if not snowing and w.snow_today <= 0:
        return None
    now = "yog'moqda" if snowing else "yo'q"
    today = f"{w.snow_today:.1f} sm kutilmoqda" if w.snow_today > 0 else "yo'q"
    return f"❄️ Qor: hozir {now}, bugun {today}"


def format_weather(city: str, w: Weather) -> str:
    emoji, description = _WMO.get(w.code, ("🌡", "Noma'lum"))
    lines = [
        f"{emoji} <b>{escape(city)}: ob-havo</b>",
        "",
        f"🌡 Hozir: <b>{w.temperature:+.0f}°C</b> (his qilinadi {w.feels_like:+.0f}°C)",
        f"📊 Bugun: {w.temp_min:+.0f}°C … {w.temp_max:+.0f}°C",
        f"☁️ {description}",
        f"💧 Namlik: {w.humidity}%",
        _wind_line(w),
        *_rain_lines(w),
    ]
    if (snow := _snow_line(w)) is not None:
        lines.append(snow)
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
                    "wind_speed_10m,wind_direction_10m,wind_gusts_10m,weather_code,"
                    "rain,showers,snowfall",
                    "daily": "temperature_2m_max,temperature_2m_min,"
                    "precipitation_probability_max,rain_sum,showers_sum,snowfall_sum",
                    "hourly": "precipitation_probability,precipitation",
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
