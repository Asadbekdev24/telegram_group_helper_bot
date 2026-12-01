"""Plain domain models stored in the database."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Feature(StrEnum):
    """Bot features admins can switch on/off per group. Values are DB column names."""

    CLEAN_SERVICE = "clean_service"
    WELCOME = "welcome_enabled"
    INFO_COMMANDS = "info_commands"
    SCHEDULED_POSTS = "scheduled_posts"


class PostKind(StrEnum):
    """Types of content that can be posted on a schedule or on demand."""

    WEATHER = "weather"
    RATES = "rates"
    CRYPTO = "crypto"
    TEXT = "text"


@dataclass(slots=True)
class ChatSettings:
    chat_id: int
    title: str
    is_active: bool
    clean_service: bool
    welcome_enabled: bool
    info_commands: bool
    scheduled_posts: bool
    welcome_text: str | None
    welcome_ttl: int  # seconds; 0 = never delete the welcome message
    city: str
    latitude: float
    longitude: float
    timezone: str

    def is_enabled(self, feature: Feature) -> bool:
        return bool(getattr(self, feature.value))


@dataclass(slots=True)
class Schedule:
    id: int
    chat_id: int
    time: str  # "HH:MM" in the chat's timezone
    kind: PostKind
    payload: str | None  # message body for PostKind.TEXT
    last_sent: str | None  # "YYYY-MM-DD HH:MM" (local) of the last delivery, de-duplicates sends
