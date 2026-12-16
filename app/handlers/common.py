"""/start, /help and bot membership lifecycle."""

from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.filters import IS_MEMBER, IS_NOT_MEMBER, ChatMemberUpdatedFilter, Command, CommandStart
from aiogram.types import ChatMemberUpdated, Message

from app import texts
from app.db.models import PostKind
from app.db.repositories import ChatRepository
from app.keyboards.settings import add_to_group_keyboard
from app.services.cooldown import Cooldown
from app.services.providers import ContentService

logger = logging.getLogger(__name__)
router = Router(name="common")


@router.message(CommandStart(), F.chat.type == "private")
async def start_private(message: Message, bot: Bot, content: ContentService) -> None:
    me = await bot.me()
    await message.answer(
        texts.start_message(PostKind.CRYPTO in content.kinds),
        reply_markup=add_to_group_keyboard(me.username or ""),
    )


@router.message(Command("help"))
async def help_command(message: Message, info_cooldown: Cooldown, content: ContentService) -> None:
    if message.chat.type == "private" or info_cooldown.hit((message.chat.id, "help")):
        await message.answer(texts.help_text(PostKind.CRYPTO in content.kinds))


@router.my_chat_member(
    F.chat.type.in_({"group", "supergroup"}),
    ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER),
)
async def bot_added(event: ChatMemberUpdated, chats: ChatRepository, bot: Bot) -> None:
    await chats.get_or_create(event.chat.id, event.chat.title or "")
    logger.info("Added to %s (%s)", event.chat.title, event.chat.id)
    await bot.send_message(event.chat.id, texts.BOT_ADDED)


@router.my_chat_member(
    F.chat.type.in_({"group", "supergroup"}),
    ChatMemberUpdatedFilter(IS_MEMBER >> IS_NOT_MEMBER),
)
async def bot_removed(event: ChatMemberUpdated, chats: ChatRepository) -> None:
    if await chats.get(event.chat.id) is not None:
        await chats.update(event.chat.id, is_active=False)
    logger.info("Removed from %s (%s)", event.chat.title, event.chat.id)


@router.message(F.migrate_to_chat_id)
async def group_migrated(message: Message, chats: ChatRepository) -> None:
    assert message.migrate_to_chat_id is not None
    await chats.migrate_id(message.chat.id, message.migrate_to_chat_id)
    logger.info("Chat %s migrated to %s", message.chat.id, message.migrate_to_chat_id)
