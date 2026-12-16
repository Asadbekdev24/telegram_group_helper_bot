"""Application configuration loaded from environment variables / `.env`."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.utils import parse_hhmm


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    bot_token: SecretStr
    db_path: Path = Path("data/bot.db")
    log_level: str = "INFO"

    # Defaults applied to every newly registered group (admins can change them per group).
    default_timezone: str = "Asia/Tashkent"
    default_city: str = "Toshkent"
    default_latitude: float = 41.2995
    default_longitude: float = 69.2401

    # Telegram user ids of the bot's owner(s). Only they can change the promo footer (/promo).
    owner_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)

    # Taxi-bot promotion appended to every message the bot sends.
    # Leave TAXI_BOT_URL empty to disable the footer until the taxi bot is live.
    taxi_bot_url: str = ""
    taxi_bot_text: str = "🚕 Taksi kerakmi? Tez, qulay va arzon — bir zumda buyurtma bering:"
    taxi_bot_link_text: str = "Taksi chaqirish"

    # Data sources.
    currencies: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["USD", "RUB", "KZT"]
    )
    # bank.uz page slugs (https://bank.uz/uz/currency/bank/<slug>) of the banks to show.
    rate_banks: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "nbu",
            "xalq-bank",
            "agrobank",
            "hamkorbank",
            "invest-finance-bank",
            "universalbank",
            "aloqabank",
        ]
    )
    rates_region: str = "Beshariq"
    rates_request_pause: float = 0.5  # seconds between bank.uz page requests
    # Crypto prices are switched off for now; set CRYPTO_ENABLED=true to bring /crypto back.
    crypto_enabled: bool = False
    crypto_ids: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["bitcoin", "ethereum", "the-open-network", "tether"]
    )
    http_timeout: float = 10.0
    # Exchange rates are fetched once a day at this time (default timezone) and then reused.
    rates_refresh_time: str = "08:00"

    # Behaviour tuning.
    info_command_cooldown: int = 60  # seconds between identical info commands in one chat
    welcome_batch_delay: float = 4.0  # join events are batched into one welcome message
    max_schedules_per_chat: int = 20

    _split = field_validator("currencies", "crypto_ids", "rate_banks", "owner_ids", mode="before")(
        _split_csv
    )

    @field_validator("rates_refresh_time")
    @classmethod
    def _validate_refresh_time(cls, value: str) -> str:
        hhmm = parse_hhmm(value)
        if hhmm is None:
            raise ValueError("RATES_REFRESH_TIME must look like 08:00")
        return hhmm

    @field_validator("default_timezone")
    @classmethod
    def _validate_tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown timezone: {value}") from exc
        return value

    @field_validator("currencies")
    @classmethod
    def _upper(cls, value: list[str]) -> list[str]:
        return [item.upper() for item in value]

    @field_validator("rate_banks")
    @classmethod
    def _lower(cls, value: list[str]) -> list[str]:
        return [item.lower() for item in value]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
