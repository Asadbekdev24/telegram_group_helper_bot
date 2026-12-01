"""Member join tracking (for welcomes) and admin-list cache invalidation.

Joins are detected from `chat_member` updates rather than "joined" service messages: they
arrive even when the group hides join messages, and cover users who joined via invite link
or join request. The bot must be an administrator to receive them.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.filters import IS_MEMBER, IS_NOT_MEMBER, ChatMemberUpdatedFilter
from aiogram.types import ChatMemberUpdated

from app.db.models import ChatSettings
from app.services.admins import AdminCache
from app.services.welcome import WelcomeService

router = Router(name="members")
router.chat_member.filter(F.chat.type.in_({"group", "supergroup"}))

_ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}


@router.chat_member(ChatMemberUpdatedFilter(IS_NOT_MEMBER >> IS_MEMBER))
async def member_joined(
    event: ChatMemberUpdated, chat_settings: ChatSettings, welcome: WelcomeService
) -> None:
    if chat_settings.welcome_enabled:
        welcome.enqueue(event.chat.id, event.new_chat_member.user)


@router.chat_member()
async def member_changed(event: ChatMemberUpdated, admins: AdminCache) -> None:
    old, new = event.old_chat_member.status, event.new_chat_member.status
    if (old in _ADMIN_STATUSES) != (new in _ADMIN_STATUSES):
        admins.invalidate(event.chat.id)
