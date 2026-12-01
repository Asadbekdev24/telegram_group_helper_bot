"""Filter that passes only for administrators of the current group."""

from __future__ import annotations

from aiogram.filters import Filter
from aiogram.types import CallbackQuery, Message

from app.services.admins import AdminCache


class IsGroupAdmin(Filter):
    """Passes for group admins, including anonymous admins posting "as the group".

    Non-admins are rejected silently (for messages) so ordinary members can't make the bot
    spam the chat with refusals; callback queries get a short alert instead.
    """

    def __init__(self, alert: str | None = None) -> None:
        self._alert = alert

    async def __call__(self, event: Message | CallbackQuery, admins: AdminCache) -> bool:
        message = event if isinstance(event, Message) else event.message
        if message is None or message.chat.type not in {"group", "supergroup"}:
            return False
        chat_id = message.chat.id
        if isinstance(event, Message) and event.sender_chat and event.sender_chat.id == chat_id:
            return True  # anonymous admin
        if event.from_user and await admins.is_admin(chat_id, event.from_user.id):
            return True
        if isinstance(event, CallbackQuery) and self._alert:
            await event.answer(self._alert, show_alert=True)
        return False
