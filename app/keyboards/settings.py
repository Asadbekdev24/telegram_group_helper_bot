"""Inline keyboards and their callback-data schemas."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app import texts
from app.db.models import ChatSettings, Feature, Schedule


class SettingsCb(CallbackData, prefix="set"):
    action: str  # "toggle" | "close"
    feature: str = ""


class PostCb(CallbackData, prefix="post"):
    action: str  # "del"
    id: int


def settings_keyboard(chat: ChatSettings) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for feature, label in texts.FEATURE_LABELS.items():
        mark = "✅" if chat.is_enabled(feature) else "❌"
        builder.button(
            text=f"{mark} {label}",
            callback_data=SettingsCb(action="toggle", feature=feature.value),
        )
    builder.button(text=texts.SETTINGS_CLOSE, callback_data=SettingsCb(action="close"))
    builder.adjust(1)
    return builder.as_markup()


def posts_keyboard(schedules: list[Schedule]) -> InlineKeyboardMarkup | None:
    if not schedules:
        return None
    builder = InlineKeyboardBuilder()
    for s in schedules:
        builder.button(text=f"🗑 #{s.id} ({s.time})", callback_data=PostCb(action="del", id=s.id))
    builder.adjust(3)
    return builder.as_markup()


def add_to_group_keyboard(bot_username: str) -> InlineKeyboardMarkup:
    url = f"https://t.me/{bot_username}?startgroup=true&admin=delete_messages"
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=texts.ADD_TO_GROUP_BUTTON, url=url)]]
    )


def feature_from_value(value: str) -> Feature | None:
    try:
        return Feature(value)
    except ValueError:
        return None
