"""End-to-end tests: real updates through the real dispatcher, fake Bot API underneath."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText
from aiogram.types import Chat, User

from app.db.models import Feature
from app.keyboards.settings import PostCb, SettingsCb
from tests.conftest import ADMIN, GROUP, MEMBER, TAXI_URL, Harness, _build_harness


async def test_join_and_leave_service_messages_are_deleted(harness: Harness) -> None:
    msg = await harness.message("", user=MEMBER, new_chat_members=[MEMBER])
    deletes = harness.session.of(DeleteMessage)
    assert [(d.chat_id, d.message_id) for d in deletes] == [(GROUP.id, msg.message_id)]

    harness.session.clear()
    msg = await harness.message("", user=MEMBER, left_chat_member=MEMBER)
    assert harness.session.of(DeleteMessage)[0].message_id == msg.message_id


async def test_service_cleanup_can_be_disabled(harness: Harness) -> None:
    await harness.command("/settings")  # registers the group
    await harness.callback(SettingsCb(action="toggle", feature=Feature.CLEAN_SERVICE).pack())
    harness.session.clear()
    await harness.message("", user=MEMBER, new_chat_members=[MEMBER])
    assert harness.session.of(DeleteMessage) == []


async def test_welcome_is_batched_and_carries_taxi_footer(harness: Harness) -> None:
    users = [MEMBER.model_copy(update={"id": 100 + i, "first_name": f"U{i}"}) for i in range(3)]
    for user in users:
        await harness.join(user)
    assert harness.session.sent() == []  # still batching
    await asyncio.sleep(0.15)

    sent = harness.session.sent()
    assert len(sent) == 1, "three joins must produce a single welcome"
    text = sent[0].text
    assert all(f"tg://user?id={u.id}" in text for u in users)
    assert "Test Group" in text
    assert TAXI_URL in text  # promo footer appended by the request middleware


async def test_custom_welcome_text_and_html_escaping(harness: Harness) -> None:
    await harness.command("/setwelcome Salom {name}! {group} qoidalari: {unknown}")
    harness.session.clear()
    evil = MEMBER.model_copy(update={"id": 77, "first_name": "<script>"})
    await harness.join(evil)
    await asyncio.sleep(0.15)
    text = harness.session.sent()[0].text
    assert "&lt;script&gt;" in text and "<script>" not in text
    assert "{unknown}" in text  # stray braces are harmless


async def test_non_admin_cannot_use_admin_commands(harness: Harness) -> None:
    await harness.command("/settings", user=MEMBER)
    await harness.command("/addpost 08:00 weather", user=MEMBER)
    assert harness.session.sent() == []  # silently ignored, no spam


async def test_non_admin_cannot_toggle_settings(harness: Harness) -> None:
    await harness.command("/settings")
    harness.session.clear()
    await harness.callback(SettingsCb(action="toggle", feature=Feature.WELCOME).pack(), user=MEMBER)
    answers = harness.session.of(AnswerCallbackQuery)
    assert answers and answers[0].show_alert
    assert harness.session.of(EditMessageText) == []


async def test_settings_toggle_updates_panel(harness: Harness) -> None:
    await harness.command("/settings")
    panel = harness.session.sent()[0]
    assert "Guruh sozlamalari" in panel.text
    harness.session.clear()

    await harness.callback(SettingsCb(action="toggle", feature=Feature.WELCOME).pack())
    edit = harness.session.of(EditMessageText)[0]
    buttons = [b.text for row in edit.reply_markup.inline_keyboard for b in row]
    assert any(b.startswith("❌") and "kutib olish" in b for b in buttons)


async def test_info_commands_with_cooldown(harness: Harness) -> None:
    await harness.command("/weather", user=MEMBER)
    await harness.command("/weather", user=MEMBER)  # within cooldown -> ignored
    await harness.command("/rates", user=MEMBER)
    await harness.command("/crypto", user=MEMBER)
    texts = [m.text for m in harness.session.sent()]
    assert len(texts) == 3
    assert "Toshkent" in texts[0] and "+7°C" in texts[0]
    assert "Valyuta kurslari — Beshariq banklari" in texts[1]
    assert "Banklarga dollarni sotish bo'yicha eng yaxshi kurslar:" in texts[1]
    assert "Xalq banki" in texts[1] and "Yangilangan:" in texts[1]
    assert "26.90" in texts[1]  # KZT keeps its decimals
    assert 'Manba: <a href="https://bank.uz/uz/currency">bank.uz</a>' in texts[1]
    assert "BTC" in texts[2] and "97 123.45" in texts[2]
    assert all(TAXI_URL in t for t in texts)


async def test_info_commands_respect_toggle(harness: Harness) -> None:
    await harness.command("/settings")
    await harness.callback(SettingsCb(action="toggle", feature=Feature.INFO_COMMANDS).pack())
    harness.session.clear()
    await harness.command("/weather", user=MEMBER)
    assert harness.session.sent() == []


async def test_info_command_reports_source_outage(harness: Harness) -> None:
    harness.http.fail = True
    await harness.command("/rates", user=MEMBER)
    assert "javob bermayapti" in harness.session.sent()[0].text


async def test_setcity_updates_location_and_timezone(harness: Harness) -> None:
    await harness.command("/setcity Samarqand")
    assert "Samarqand" in harness.session.sent()[0].text
    chats = harness.dp["chats"]
    chat = await chats.get(GROUP.id)
    assert (chat.city, chat.timezone) == ("Samarqand", "Asia/Samarkand")


async def test_settz_validation(harness: Harness) -> None:
    await harness.command("/settz Mars/Olympus")
    assert "Noto'g'ri" in harness.session.sent()[0].text
    await harness.command("/settz Europe/Moscow")
    chat = await harness.dp["chats"].get(GROUP.id)
    assert chat.timezone == "Europe/Moscow"


async def test_schedule_lifecycle_and_delivery(harness: Harness) -> None:
    await harness.command("/settz UTC")
    await harness.command("/addpost 8:05 weather")
    await harness.command("/addpost 08:05 text <b>Yig'ilish</b> soat 9 da")
    await harness.command("/addpost 25:00 rates")
    await harness.command("/addpost 09:00 gold")
    replies = [m.text for m in harness.session.sent()]
    assert "#1" in replies[1] and "08:05" in replies[1]
    assert "#2" in replies[2]
    assert "noto'g'ri" in replies[3]
    assert "Noma'lum tur" in replies[4]

    harness.session.clear()
    now = datetime(2026, 11, 30, 8, 5, 30, tzinfo=UTC)
    assert await harness.scheduler.tick(now) == 2
    sent = harness.session.sent()
    assert any("ob-havo" in m.text for m in sent)
    assert any("Yig'ilish" in m.text for m in sent)
    assert all(TAXI_URL in m.text for m in sent)

    # Same slot again (e.g. restart within the minute) must not re-send.
    assert await harness.scheduler.tick(now) == 0

    harness.session.clear()
    await harness.command("/posts")
    listing = harness.session.sent()[0]
    assert "#1" in listing.text and "#2" in listing.text
    await harness.callback(PostCb(action="del", id=1).pack())
    await harness.command("/delpost 2")
    assert await harness.dp["schedules"].list_for_chat(GROUP.id) == []


async def test_scheduled_posts_toggle_pauses_delivery(harness: Harness) -> None:
    await harness.command("/settz UTC")
    await harness.command("/addpost 10:00 rates")
    await harness.callback(SettingsCb(action="toggle", feature=Feature.SCHEDULED_POSTS).pack())
    now = datetime(2026, 11, 30, 10, 0, 1, tzinfo=UTC)
    assert await harness.scheduler.tick(now) == 0


async def test_admin_cache_invalidated_on_promotion(harness: Harness) -> None:
    await harness.command("/settings", user=MEMBER)
    assert harness.session.sent() == []
    harness.session.admin_ids.add(MEMBER.id)
    await harness.promote(MEMBER)
    await harness.command("/settings", user=MEMBER)
    assert len(harness.session.sent()) == 1


async def test_private_start_has_add_to_group_button(harness: Harness) -> None:
    from aiogram.types import Chat

    private = Chat(id=ADMIN.id, type="private")
    await harness.command("/start", chat=private)
    msg = harness.session.sent()[0]
    url = msg.reply_markup.inline_keyboard[0][0].url
    assert "startgroup" in url
    assert TAXI_URL in msg.text


async def test_help_mentions_crypto_when_enabled(harness: Harness) -> None:
    await harness.command("/help", user=MEMBER)
    text = harness.session.sent()[0].text
    assert "/crypto" in text and "weather|rates|crypto" in text


async def test_help_hides_crypto_when_disabled(harness_no_crypto: Harness) -> None:
    await harness_no_crypto.command("/help", user=MEMBER)
    text = harness_no_crypto.session.sent()[0].text
    assert "crypto" not in text
    assert "/rates" in text


async def test_crypto_commands_do_nothing_when_disabled(harness_no_crypto: Harness) -> None:
    await harness_no_crypto.command("/crypto", user=MEMBER)
    await harness_no_crypto.command("/kripto", user=MEMBER)
    assert harness_no_crypto.session.sent() == []
    await harness_no_crypto.command("/rates", user=MEMBER)  # the other commands still work
    assert len(harness_no_crypto.session.sent()) == 1
    assert harness_no_crypto.http.calls and not any(
        "coingecko" in c for c in harness_no_crypto.http.calls
    )


async def test_private_start_does_not_promise_crypto_when_disabled(
    harness_no_crypto: Harness,
) -> None:
    from aiogram.types import Chat

    await harness_no_crypto.command("/start", chat=Chat(id=ADMIN.id, type="private"))
    text = harness_no_crypto.session.sent()[0].text
    assert "kripto" not in text and "valyuta kurslarini" in text


async def test_crypto_posts_cannot_be_scheduled_when_disabled(harness_no_crypto: Harness) -> None:
    await harness_no_crypto.command("/addpost 10:00 crypto")
    reply = harness_no_crypto.session.sent()[0].text
    assert "Noma'lum tur" in reply and "weather, rates, text" in reply and "crypto, " not in reply
    assert await harness_no_crypto.dp["schedules"].list_for_chat(GROUP.id) == []

    harness_no_crypto.session.clear()
    await harness_no_crypto.command("/addpost")
    assert "crypto" not in harness_no_crypto.session.sent()[0].text


async def test_an_old_crypto_schedule_is_listed_but_never_sent_when_disabled(
    harness_no_crypto: Harness,
) -> None:
    from app.db.models import PostKind

    h = harness_no_crypto
    await h.command("/settz UTC")
    await h.dp["schedules"].add(GROUP.id, "10:00", PostKind.CRYPTO, None)
    h.session.clear()
    await h.command("/posts")
    assert "crypto (o'chirilgan)" in h.session.sent()[0].text

    h.session.clear()
    assert await h.scheduler.tick(datetime(2026, 11, 30, 10, 0, 30, tzinfo=UTC)) == 0
    assert h.session.sent() == []


def test_command_menu_hides_crypto_when_disabled() -> None:
    from app.main import admin_commands, member_commands

    assert "crypto" in [c.command for c in member_commands(True)]
    assert "crypto" not in [c.command for c in member_commands(False)]
    assert "crypto" not in [c.command for c in admin_commands(False)]
    assert "settings" in [c.command for c in admin_commands(False)]


OWNER = User(id=777, is_bot=False, first_name="Owner")
OWNER_CHAT = Chat(id=777, type="private")


@pytest.fixture
async def owner_harness(tmp_path: Path) -> AsyncIterator[Harness]:
    async for h in _build_harness(tmp_path, owner_ids=[OWNER.id]):
        yield h


async def test_only_the_owner_can_change_the_promo(owner_harness: Harness) -> None:
    h = owner_harness
    # a group admin, in the group and in private, is ignored
    await h.command("/promo off", user=ADMIN)
    await h.command("/promo off", user=ADMIN, chat=Chat(id=ADMIN.id, type="private"))
    assert h.session.sent() == []

    await h.command("/promo off", user=OWNER, chat=OWNER_CHAT)
    assert "o'chirilgan" in h.session.sent()[0].text
    assert "➖➖➖" not in h.session.sent()[0].text  # footer is gone right away

    h.session.clear()
    await h.command("/promo url https://t.me/new_taxi_bot", user=OWNER, chat=OWNER_CHAT)
    await h.command("/promo on", user=OWNER, chat=OWNER_CHAT)
    h.session.clear()
    await h.command("/help", user=MEMBER)
    assert "https://t.me/new_taxi_bot" in h.session.sent()[0].text

    h.session.clear()
    await h.command("/promo url nonsense", user=OWNER, chat=OWNER_CHAT)
    assert "https://" in h.session.sent()[0].text


async def test_promo_is_closed_when_no_owner_is_configured(harness: Harness) -> None:
    await harness.command("/promo off", user=ADMIN, chat=Chat(id=ADMIN.id, type="private"))
    assert harness.session.sent() == []
