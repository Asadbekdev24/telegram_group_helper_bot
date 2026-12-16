"""Owner-only controls (private chat with the bot). Group admins cannot reach these."""

from __future__ import annotations

from html import escape

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from app.filters import IsOwner
from app.services.promo import PromoService, PromoSettings

router = Router(name="owner")
router.message.filter(IsOwner())

MAX_TEXT = 300

USAGE = (
    "<b>Reklama (taksi bot) bloki</b>\n"
    "Holati: {state}\n"
    "Matn: {text}\n"
    "Havola: {url}\n"
    "Havola matni: {link}\n\n"
    "<code>/promo on</code> / <code>/promo off</code> — yoqish / o'chirish\n"
    "<code>/promo text &lt;matn&gt;</code> — reklama matni\n"
    "<code>/promo url &lt;https://t.me/...&gt;</code> — bot havolasi\n"
    "<code>/promo link &lt;matn&gt;</code> — havola nomi\n"
    "<code>/promo reset</code> — .env dagi qiymatlarga qaytarish"
)


def _show(s: PromoSettings) -> str:
    return USAGE.format(
        state="✅ yoqilgan" if s.enabled and s.url else "⛔️ o'chirilgan",
        text=escape(s.text),
        url=escape(s.url) or "— (o'rnatilmagan)",
        link=escape(s.link_text),
    )


@router.message(Command("promo"))
async def promo(message: Message, command: CommandObject, promo_service: PromoService) -> None:
    parts = (command.args or "").split(maxsplit=1)
    action = parts[0].lower() if parts else ""
    value = parts[1].strip() if len(parts) > 1 else ""

    if action == "on":
        current = await promo_service.update(enabled=True)
    elif action == "off":
        current = await promo_service.update(enabled=False)
    elif action == "reset":
        current = await promo_service.reset()
    elif action in {"text", "link"}:
        if not value or len(value) > MAX_TEXT:
            await message.answer(f"Matn bo'sh bo'lmasligi va {MAX_TEXT} belgidan oshmasligi kerak.")
            return
        field = "text" if action == "text" else "link_text"
        current = await promo_service.update(**{field: value})
    elif action == "url":
        if not value.startswith(("https://", "http://")) or " " in value:
            await message.answer(
                "Havola https:// bilan boshlanishi kerak. Masalan: https://t.me/beshariqcity_bot"
            )
            return
        current = await promo_service.update(url=value)
    else:
        current = await promo_service.get()
    await message.answer(_show(current))
