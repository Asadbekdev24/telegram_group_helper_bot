"""Test harness: a fake Bot API session and fake HTTP sources, so the real dispatcher,
handlers, middlewares and DB run end-to-end without network access."""

from __future__ import annotations

import itertools
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageText,
    GetChatAdministrators,
    GetMe,
    SendMessage,
    TelegramMethod,
)
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatMemberAdministrator,
    ChatMemberLeft,
    ChatMemberMember,
    ChatMemberOwner,
    ChatMemberUpdated,
    Message,
    Update,
    User,
)

from app.config import Settings
from app.db.database import Database
from app.main import build_dispatcher, create_bot
from app.services.http import HttpClient
from app.services.scheduler import Scheduler
from app.services.tasks import TaskRunner

FIXTURES: dict[str, Any] = {
    "api.open-meteo.com": {
        "current": {
            "time": "2026-12-03T10:15",
            "temperature_2m": 7.4,
            "apparent_temperature": 4.9,
            "relative_humidity_2m": 61,
            "wind_speed_10m": 3.2,
            "wind_direction_10m": 225,
            "wind_gusts_10m": 6.1,
            "weather_code": 2,
            "rain": 0.0,
            "showers": 0.0,
            "snowfall": 0.0,
        },
        "daily": {
            "temperature_2m_max": [11.0],
            "temperature_2m_min": [2.0],
            "precipitation_probability_max": [10],
            "rain_sum": [0.0],
            "showers_sum": [0.0],
            "snowfall_sum": [0.0],
        },
        "hourly": {
            "time": [f"2026-12-03T{hour:02d}:00" for hour in range(24)],
            "precipitation_probability": [10 if hour == 15 else 0 for hour in range(24)],
            "precipitation": [0.0] * 24,
            "rain": [0.0] * 24,
            "showers": [0.0] * 24,
        },
    },
    "geocoding-api.open-meteo.com": {
        "results": [
            {
                "name": "Samarqand",
                "latitude": 39.65,
                "longitude": 66.96,
                "timezone": "Asia/Samarkand",
            }
        ]
    },
    "api.coingecko.com": {
        "bitcoin": {"usd": 97123.45, "usd_24h_change": 1.234},
        "ethereum": {"usd": 3456.7, "usd_24h_change": -0.5},
    },
}

_CURRENCY_TITLES = {
    "USD": "AQSH dollari",
    "EUR": "Evro",
    "RUB": "Rossiya rubli",
    "KZT": "Qozog'iston tengesi",
}
# bank slug -> currency -> (sotib olish, sotish) exactly as bank.uz prints them.
BANK_RATES: dict[str, dict[str, tuple[str, str]]] = {
    "nbu": {"USD": ("11 900", "12 000"), "RUB": ("150", "160"), "KZT": ("24", "26")},
    "xalq-bank": {"USD": ("11 970", "12 040"), "RUB": ("152", "158"), "KZT": ("25.50", "26.90")},
    "agrobank": {"USD": ("11 970", "12 050"), "RUB": ("151", "159"), "KZT": ("25", "27")},
    "asaka-bank": {"USD": ("12 000", "12 030"), "RUB": ("153", "157"), "KZT": ("25", "26.5")},
    "ipoteka-bank": {"USD": ("11 980", "12 045"), "RUB": ("150", "158"), "KZT": ("24.8", "26.7")},
    "mikrokreditbank": {"USD": ("11 950", "12 060"), "RUB": ("149", "160"), "KZT": ("24.5", "27")},
}


def bank_page(rows: dict[str, tuple[str, str]]) -> str:
    """A bank.uz bank page: a sidebar of unrelated 'best rate' items, then one row per currency."""
    html = [
        '<div class="bc-inner-block-left-texts"><div class="bc-inner-block-left-text">'
        '<a href="/uz/currency/bank/asaka-bank"><span class="medium-text"> Asakabank </span>'
        '</a></div><span class="medium-text green-date"> 12 000 so\'m </span></div>'
    ]
    for code, (buy, sell) in rows.items():
        html.append(
            '<div class="bc-inner-block-left-text"><a href="/uz/currency/x"> '
            f'<span class="medium-text"> {_CURRENCY_TITLES[code]} </span></a></div> '
            f'<div class="col-2"><span class="medium-text"> Sotib olish</span>'
            f'<span class="medium-text"> {buy} </span></div> '
            f'<div class="col-2"><span class="medium-text"> Sotish</span>'
            f'<span class="medium-text">{sell}</span> </div> '
            '<div class="col-3"><span class="medium-text"> Yangilanish vaqti</span>'
            '<span class="green-date"> 03.12.2026 08:56 </span></div> </div>'
        )
    return "\n".join(html)


TAXI_URL = "https://t.me/test_taxi_bot"
BOT_ID = 1000
ADMIN = User(id=1, is_bot=False, first_name="Admin")
MEMBER = User(id=2, is_bot=False, first_name="Member")
GROUP = Chat(id=-100500, type="supergroup", title="Test Group")


class FakeHttp(HttpClient):
    def __init__(self) -> None:
        super().__init__(timeout=1)
        self.calls: list[str] = []
        self.fail = False
        self.fail_banks: set[str] = set()

    async def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        total_timeout: float | None = None,
    ) -> Any:
        from app.services.http import DataSourceError

        self.calls.append(url)
        if self.fail:
            raise DataSourceError("offline")
        host = url.split("/")[2]
        return FIXTURES[host]

    async def get_text(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        total_timeout: float | None = None,
    ) -> str:
        from app.services.http import DataSourceError

        self.calls.append(url)
        slug = url.rsplit("/", 1)[1]
        if self.fail or slug in self.fail_banks or slug not in BANK_RATES:
            raise DataSourceError("offline")
        return bank_page(BANK_RATES[slug])


class FakeSession(BaseSession):
    """Records every Bot API call and returns plausible results."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.admin_ids: set[int] = {ADMIN.id}
        self._ids = itertools.count(10_000)

    async def close(self) -> None:
        pass

    async def stream_content(self, *args: Any, **kwargs: Any) -> AsyncIterator[bytes]:  # type: ignore[override]
        raise NotImplementedError
        yield b""

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[Any],
        timeout: int | None = None,  # noqa: ASYNC109 (aiogram signature)
    ) -> Any:
        self.requests.append(method)
        if isinstance(method, GetMe):
            return User(id=BOT_ID, is_bot=True, first_name="Helper", username="helper_bot")
        if isinstance(method, GetChatAdministrators):
            return [
                ChatMemberOwner(user=User(id=uid, is_bot=False, first_name="A"), is_anonymous=False)
                for uid in self.admin_ids
            ]
        if isinstance(method, SendMessage | EditMessageText):
            chat_id = method.chat_id
            return Message(
                message_id=next(self._ids),
                date=datetime.now(),
                chat=Chat(id=int(chat_id or 0), type="supergroup"),
                text=method.text,
            )
        if isinstance(method, DeleteMessage | AnswerCallbackQuery):
            return True
        return True

    # Convenience accessors -------------------------------------------------------------
    def sent(self) -> list[SendMessage]:
        return [r for r in self.requests if isinstance(r, SendMessage)]

    def of(self, kind: type) -> list[Any]:
        return [r for r in self.requests if isinstance(r, kind)]

    def clear(self) -> None:
        self.requests.clear()


@dataclass
class Harness:
    bot: Bot
    dp: Dispatcher
    session: FakeSession
    http: FakeHttp
    scheduler: Scheduler
    runner: TaskRunner
    db: Database
    _ids: itertools.count = field(default_factory=lambda: itertools.count(1))

    async def feed(self, **update: Any) -> None:
        await self.dp.feed_update(self.bot, Update(update_id=next(self._ids), **update))

    async def message(
        self, text: str, user: User = ADMIN, chat: Chat = GROUP, **kw: Any
    ) -> Message:
        msg = Message(
            message_id=next(self._ids),
            date=datetime.now(),
            chat=chat,
            from_user=user,
            text=text,
            **kw,
        ).as_(self.bot)
        await self.feed(message=msg)
        return msg

    async def command(self, text: str, user: User = ADMIN, chat: Chat = GROUP) -> Message:
        from aiogram.types import MessageEntity

        cmd_len = len(text.split()[0])
        return await self.message(
            text, user, chat, entities=[MessageEntity(type="bot_command", offset=0, length=cmd_len)]
        )

    async def callback(self, data: str, user: User = ADMIN, message_text: str = "panel") -> None:
        msg = Message(message_id=999, date=datetime.now(), chat=GROUP, text=message_text)
        query = CallbackQuery(
            id=str(next(self._ids)), from_user=user, chat_instance="ci", data=data, message=msg
        )
        await self.feed(callback_query=query)

    async def join(self, user: User) -> None:
        event = ChatMemberUpdated(
            chat=GROUP,
            from_user=user,
            date=datetime.now(),
            old_chat_member=ChatMemberLeft(user=user),
            new_chat_member=ChatMemberMember(user=user),
        )
        await self.feed(chat_member=event)

    async def promote(self, user: User) -> None:
        event = ChatMemberUpdated(
            chat=GROUP,
            from_user=ADMIN,
            date=datetime.now(),
            old_chat_member=ChatMemberMember(user=user),
            new_chat_member=ChatMemberAdministrator(
                user=user, can_be_edited=False, is_anonymous=False, can_manage_chat=True,
                can_delete_messages=True, can_manage_video_chats=False, can_restrict_members=True,
                can_promote_members=False, can_change_info=False, can_invite_users=True,
                can_post_stories=False, can_edit_stories=False, can_delete_stories=False,
                can_send_welcome_messages=False,
            ),
        )  # fmt: skip
        await self.feed(chat_member=event)


def make_settings(tmp_path: Path, **overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "bot_token": "42:TEST",
        "db_path": tmp_path / "test.db",
        "taxi_bot_url": TAXI_URL,
        "welcome_batch_delay": 0.05,
        "rates_request_pause": 0,
        "rate_banks": list(BANK_RATES),
        "info_command_cooldown": 60,
        "crypto_ids": ["bitcoin", "ethereum"],
        "currencies": ["USD", "RUB", "KZT"],
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


async def _build_harness(tmp_path: Path, **overrides: Any) -> AsyncIterator[Harness]:
    config = make_settings(tmp_path, **overrides)
    session = FakeSession()
    bot = create_bot(config, session=session)
    db = Database(config.db_path)
    await db.connect()
    http = FakeHttp()
    runner = TaskRunner()
    dp, scheduler = build_dispatcher(bot, config, db, http, runner)
    yield Harness(bot, dp, session, http, scheduler, runner, db)
    await runner.shutdown()
    await db.close()
    # Handler modules own module-level routers, which aiogram lets attach to one parent
    # only; detach them so the next test can build a fresh dispatcher.
    for root in dp.sub_routers:
        for child in root.sub_routers:
            child._parent_router = None


@pytest.fixture
async def harness(tmp_path: Path) -> AsyncIterator[Harness]:
    """Everything switched on, crypto included, so the crypto code stays covered."""
    async for h in _build_harness(tmp_path, crypto_enabled=True):
        yield h


@pytest.fixture
async def harness_no_crypto(tmp_path: Path) -> AsyncIterator[Harness]:
    """The production default: crypto switched off."""
    async for h in _build_harness(tmp_path):
        yield h
