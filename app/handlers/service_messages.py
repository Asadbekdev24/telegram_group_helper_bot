"""Removes "X joined the group" / "X left the group" service messages."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.types import Message

from app.db.models import ChatSettings
from app.services.tasks import safe_delete

router = Router(name="service_messages")
router.message.filter(F.chat.type.in_({"group", "supergroup"}))


@router.message(F.new_chat_members | F.left_chat_member)
async def clean_join_leave(message: Message, bot: Bot, chat_settings: ChatSettings) -> None:
    if chat_settings.clean_service:
        await safe_delete(bot, message.chat.id, message.message_id)
