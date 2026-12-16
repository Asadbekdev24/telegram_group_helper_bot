"""All user-facing strings (Uzbek, Latin script) in one place.

Keeping copy out of handlers makes it trivial to edit wording or add another language later.
"""

from __future__ import annotations

from app.db.models import Feature, PostKind

FEATURE_LABELS: dict[Feature, str] = {
    Feature.CLEAN_SERVICE: "Kirdi/chiqdi xabarlarini o'chirish",
    Feature.WELCOME: "Yangi a'zolarni kutib olish",
    Feature.INFO_COMMANDS: "Ob-havo / kurs buyruqlari",
    Feature.SCHEDULED_POSTS: "Rejalashtirilgan xabarlar",
}

POST_KIND_ALIASES: dict[str, PostKind] = {
    "weather": PostKind.WEATHER,
    "obhavo": PostKind.WEATHER,
    "ob-havo": PostKind.WEATHER,
    "rates": PostKind.RATES,
    "kurs": PostKind.RATES,
    "valyuta": PostKind.RATES,
    "crypto": PostKind.CRYPTO,
    "kripto": PostKind.CRYPTO,
    "text": PostKind.TEXT,
    "matn": PostKind.TEXT,
}

DEFAULT_WELCOME = (
    "👋 Assalomu alaykum, {name}!\n"
    "<b>{group}</b> guruhiga xush kelibsiz.\n\n"
    "Iltimos, guruh qoidalariga rioya qiling: hurmat, reklama va spam yo'q."
)

_START_PRIVATE = (
    "👋 Salom! Men guruhlarni boshqaruvchi yordamchi botman.\n\n"
    "<b>Nimalar qila olaman:</b>\n"
    '• "Kirdi / chiqdi" xabarlarini avtomatik o\'chiraman\n'
    "• Yangi a'zolarga guruh haqida ma'lumot beraman\n"
    "• {INFO} yuboraman\n"
    "• Admin belgilagan vaqtda avtomatik xabarlar joylayman\n\n"
    "Meni guruhingizga qo'shing va <b>xabarlarni o'chirish</b> huquqi bilan admin qiling."
)
ADD_TO_GROUP_BUTTON = "➕ Guruhga qo'shish"

_HELP = (
    "<b>Hamma uchun:</b>\n"
    "/weather — ob-havo\n"
    "/rates — banklardagi valyuta kurslari\n"
    "{CRYPTO_LINE}\n"
    "<b>Adminlar uchun:</b>\n"
    "/settings — funksiyalarni yoqish/o'chirish\n"
    "/setwelcome <code>matn</code> — kutib olish matni (yoki xabarga javob tariqasida). "
    "<code>{name}</code> va <code>{group}</code> o'rniga ism va guruh nomi qo'yiladi\n"
    "/welcome — joriy kutib olish matnini ko'rish\n"
    "/resetwelcome — standart matnga qaytarish\n"
    "/welcomettl <code>daqiqa</code> — kutib olish xabari necha daqiqadan keyin o'chsin "
    "(0 — o'chirilmaydi)\n"
    "/setcity <code>shahar</code> — ob-havo uchun shahar\n"
    "/settz <code>Asia/Tashkent</code> — vaqt mintaqasi\n"
    "/addpost <code>08:00 {POST_KINDS}</code> — har kuni avtomatik xabar\n"
    "/addpost <code>09:30 text Matn...</code> — har kuni matnli e'lon\n"
    "/posts — rejalashtirilgan xabarlar ro'yxati\n"
    "/delpost <code>ID</code> — rejalashtirilgan xabarni o'chirish"
)

BOT_ADDED = (
    "✅ Rahmat! Ishlashim uchun meni <b>admin</b> qiling va quyidagi huquqlarni bering:\n"
    "• Xabarlarni o'chirish\n\n"
    "Sozlamalar: /settings · Yordam: /help"
)

ADMIN_ONLY = "⛔️ Bu buyruq faqat guruh adminlari uchun."
ADMIN_ONLY_ALERT = "Faqat adminlar sozlamalarni o'zgartira oladi."
GROUP_ONLY = "Bu buyruq faqat guruhlarda ishlaydi."
FEATURE_DISABLED = "Bu funksiya guruh adminlari tomonidan o'chirilgan."
SOURCE_UNAVAILABLE = "⚠️ Ma'lumot manbasi hozircha javob bermayapti. Birozdan so'ng urinib ko'ring."

SETTINGS_TITLE = (
    "⚙️ <b>Guruh sozlamalari</b>\n\n"
    "📍 Shahar: <b>{city}</b>\n"
    "🕒 Vaqt mintaqasi: <b>{tz}</b>\n"
    "🗑 Kutib olish xabari: {ttl}\n\n"
    "Funksiyani yoqish/o'chirish uchun tugmani bosing:"
)
SETTINGS_CLOSE = "✖️ Yopish"
SETTINGS_CLOSED = "⚙️ Sozlamalar yopildi."
TTL_NEVER = "o'chirilmaydi"
TTL_MINUTES = "{minutes} daqiqadan keyin o'chadi"

WELCOME_SET = "✅ Kutib olish matni saqlandi. Ko'rinishi:"
WELCOME_RESET = "✅ Kutib olish matni standart holatga qaytarildi."
WELCOME_USAGE = (
    "Foydalanish: <code>/setwelcome Matn</code> yoki kerakli xabarga javob sifatida "
    "<code>/setwelcome</code> yozing.\n<code>{name}</code> — yangi a'zo ismi, "
    "<code>{group}</code> — guruh nomi."
)
WELCOME_INVALID = "⚠️ Matnni yuborib bo'lmadi (formatlash xato bo'lishi mumkin): {error}"
WELCOME_TTL_SET = "✅ Kutib olish xabari: {value}."
WELCOME_TTL_USAGE = "Foydalanish: <code>/welcomettl 5</code> (daqiqa, 0 — o'chirilmaydi)."

CITY_USAGE = "Foydalanish: <code>/setcity Samarqand</code>"
CITY_NOT_FOUND = "❓ «{query}» topilmadi. Boshqacha yozib ko'ring."
CITY_SET = "✅ Shahar o'rnatildi: <b>{city}</b>"
CITY_SET_WITH_TZ = "✅ Shahar o'rnatildi: <b>{city}</b> (vaqt mintaqasi: {tz})"

TZ_USAGE = "Foydalanish: <code>/settz Asia/Tashkent</code>"
TZ_INVALID = "⚠️ Noto'g'ri vaqt mintaqasi: {tz}. Masalan: Asia/Tashkent, Europe/Moscow."
TZ_SET = "✅ Vaqt mintaqasi: <b>{tz}</b> (hozir {now})"

_POST_USAGE = (
    "Foydalanish:\n"
    "<code>/addpost 08:00 weather</code> — ob-havo\n"
    "<code>/addpost 09:00 rates</code> — valyuta kurslari\n"
    "{CRYPTO_USAGE}"
    "<code>/addpost 18:30 text Matn...</code> — matnli e'lon\n\n"
    "Vaqt guruh vaqt mintaqasida ({tz})."
)
POST_BAD_TIME = "⚠️ Vaqt noto'g'ri: «{value}». Format: SS:DD, masalan 08:00."
_POST_BAD_KIND = "⚠️ Noma'lum tur: «{value}». Mavjud: {KINDS}."
POST_TEXT_REQUIRED = "⚠️ Matnli e'lon uchun matn yozing: <code>/addpost 18:30 text Matn...</code>"
POST_LIMIT = "⚠️ Bir guruh uchun eng ko'pi {limit} ta rejalashtirilgan xabar."
POST_ADDED = "✅ #{id}: har kuni {time} da — {title}."
POST_ADDED_DISABLED_NOTE = (
    "\n\nℹ️ «Rejalashtirilgan xabarlar» hozir o'chirilgan — /settings orqali yoqing."
)
POSTS_EMPTY = "📭 Rejalashtirilgan xabarlar yo'q. Qo'shish: /addpost"
POSTS_HEADER = "🗓 <b>Rejalashtirilgan xabarlar</b> ({tz}):\n"
POSTS_DISABLED_NOTE = "\n⏸ Hozir o'chirilgan — /settings orqali yoqing."
POST_DELETED = "🗑 #{id} o'chirildi."
POST_NOT_FOUND = "❓ #{id} topilmadi."
DELPOST_USAGE = "Foydalanish: <code>/delpost 3</code>"


# Crypto is optional (CRYPTO_ENABLED), so every text that mentions it is built on demand.
def start_message(crypto: bool) -> str:
    info = (
        "Ob-havo, valyuta kurslari va kripto narxlarini"
        if crypto
        else "Ob-havo va valyuta kurslarini"
    )
    return _START_PRIVATE.replace("{INFO}", info)


def help_text(crypto: bool) -> str:
    return (
        _HELP.replace("{CRYPTO_LINE}", "/crypto — kripto narxlari\n" if crypto else "")
        .replace("{POST_KINDS}", "weather|rates|crypto" if crypto else "weather|rates")
        .replace("\n\n\n", "\n\n")
    )


def post_usage(tz: str, crypto: bool) -> str:
    line = "<code>/addpost 10:00 crypto</code> — kripto narxlari\n" if crypto else ""
    return _POST_USAGE.replace("{CRYPTO_USAGE}", line).replace("{tz}", tz)


def post_bad_kind(value: str, crypto: bool) -> str:
    kinds = "weather, rates, crypto, text" if crypto else "weather, rates, text"
    return _POST_BAD_KIND.replace("{KINDS}", kinds).replace("{value}", value)
