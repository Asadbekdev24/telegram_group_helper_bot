"""Admin commands for daily scheduled posts: /addpost, /posts, /delpost."""

from __future__ import annotations

import contextlib
import re
from html import escape, unescape

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from app import texts
from app.config import Settings
from app.db.models import ChatSettings, PostKind, Schedule
from app.db.repositories import ScheduleRepository
from app.filters import IsGroupAdmin
from app.keyboards.settings import PostCb, posts_keyboard
from app.services.providers import ContentService
from app.services.tasks import MessageJanitor, reply_and_clean
from app.utils import command_args_html, parse_hhmm, split_args

router = Router(name="schedules")
router.message.filter(F.chat.type.in_({"group", "supergroup"}))

PREVIEW_LEN = 40
_TAG_RE = re.compile(r"<[^>]+>")


def _describe(schedule: Schedule, content: ContentService) -> str:
    title = content.title(schedule.kind)
    if schedule.kind is PostKind.TEXT and schedule.payload:
        # Payload is stored as HTML; show a plain-text snippet so truncation can't break tags.
        plain = " ".join(unescape(_TAG_RE.sub("", schedule.payload)).split())
        snippet = plain if len(plain) <= PREVIEW_LEN else plain[:PREVIEW_LEN] + "…"
        title = f"{title}: «{escape(snippet)}»"
    return title


def _posts_text(schedules: list[Schedule], chat: ChatSettings, content: ContentService) -> str:
    if not schedules:
        return texts.POSTS_EMPTY
    lines = [texts.POSTS_HEADER.format(tz=escape(chat.timezone))]
    lines += [f"#{s.id} · <b>{s.time}</b> — {_describe(s, content)}" for s in schedules]
    if not chat.scheduled_posts:
        lines.append(texts.POSTS_DISABLED_NOTE)
    return "\n".join(lines)


@router.message(Command("addpost"), IsGroupAdmin())
async def add_post(
    message: Message,
    chat_settings: ChatSettings,
    schedules: ScheduleRepository,
    content: ContentService,
    config: Settings,
    janitor: MessageJanitor,
) -> None:
    args = split_args(message, maxsplit=2)
    if len(args) < 2:
        usage = texts.post_usage(escape(chat_settings.timezone), PostKind.CRYPTO in content.kinds)
        await reply_and_clean(message, usage, janitor)
        return
    time = parse_hhmm(args[0])
    if time is None:
        await reply_and_clean(message, texts.POST_BAD_TIME.format(value=escape(args[0])), janitor)
        return
    kind = texts.POST_KIND_ALIASES.get(args[1].lower())
    if kind is None or (kind is not PostKind.TEXT and kind not in content.kinds):
        bad_kind = texts.post_bad_kind(escape(args[1]), PostKind.CRYPTO in content.kinds)
        await reply_and_clean(message, bad_kind, janitor)
        return
    payload = command_args_html(message, skip=2) if kind is PostKind.TEXT else None
    if kind is PostKind.TEXT and not payload:
        await reply_and_clean(message, texts.POST_TEXT_REQUIRED, janitor)
        return
    if await schedules.count_for_chat(message.chat.id) >= config.max_schedules_per_chat:
        await reply_and_clean(
            message, texts.POST_LIMIT.format(limit=config.max_schedules_per_chat), janitor
        )
        return

    schedule = await schedules.add(message.chat.id, time, kind, payload)
    text = texts.POST_ADDED.format(id=schedule.id, time=time, title=_describe(schedule, content))
    if not chat_settings.scheduled_posts:
        text += texts.POST_ADDED_DISABLED_NOTE
    await reply_and_clean(message, text, janitor)


@router.message(Command("posts"), IsGroupAdmin())
async def list_posts(
    message: Message,
    chat_settings: ChatSettings,
    schedules: ScheduleRepository,
    content: ContentService,
    janitor: MessageJanitor,
) -> None:
    items = await schedules.list_for_chat(message.chat.id)
    await reply_and_clean(
        message,
        _posts_text(items, chat_settings, content),
        janitor,
        ttl=300,
        reply_markup=posts_keyboard(items),
    )


@router.message(Command("delpost"), IsGroupAdmin())
async def delete_post(
    message: Message, schedules: ScheduleRepository, janitor: MessageJanitor
) -> None:
    args = split_args(message)
    raw = args[0].lstrip("#") if len(args) == 1 else ""
    if not raw.isdigit():
        await reply_and_clean(message, texts.DELPOST_USAGE, janitor)
        return
    deleted = await schedules.delete(message.chat.id, int(raw))
    template = texts.POST_DELETED if deleted else texts.POST_NOT_FOUND
    await reply_and_clean(message, template.format(id=int(raw)), janitor)


@router.callback_query(PostCb.filter(F.action == "del"), IsGroupAdmin(texts.ADMIN_ONLY_ALERT))
async def delete_post_button(
    query: CallbackQuery,
    callback_data: PostCb,
    chat_settings: ChatSettings,
    schedules: ScheduleRepository,
    content: ContentService,
) -> None:
    if not isinstance(query.message, Message):
        await query.answer()
        return
    chat_id = query.message.chat.id
    deleted = await schedules.delete(chat_id, callback_data.id)
    items = await schedules.list_for_chat(chat_id)
    # "message is not modified" when two admins click at once.
    with contextlib.suppress(TelegramBadRequest):
        await query.message.edit_text(
            _posts_text(items, chat_settings, content), reply_markup=posts_keyboard(items)
        )
    template = texts.POST_DELETED if deleted else texts.POST_NOT_FOUND
    await query.answer(template.format(id=callback_data.id))
