"""Filter that passes only for the bot's owner, in a private chat."""

from __future__ import annotations

from aiogram.filters import Filter
from aiogram.types import Message

from app.config import Settings


class IsOwner(Filter):
    """The owner is whoever's Telegram id is listed in OWNER_IDS. Group admins never match,
    and everyone else is ignored silently."""

    async def __call__(self, message: Message, config: Settings) -> bool:
        user = message.from_user
        return message.chat.type == "private" and user is not None and user.id in config.owner_ids
