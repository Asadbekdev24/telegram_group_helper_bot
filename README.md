# Group Helper Bot

A lightweight Telegram bot for managing groups of up to ~10,000 members. It is built
on **Python 3.11+** and **aiogram 3.34**.

## Features

| Feature | Details | Toggle |
|---|---|---|
| **Join/leave cleanup** | Deletes "X joined" / "X left" service messages. | ✅ |
| **Welcome new members** | Greets new members with information about the group. Admins can customise the text. Joins that arrive in a burst get one combined message. The previous welcome is removed, and the welcome deletes itself after a configurable time. | ✅ |
| **Info commands** | `/weather`, `/rates` (buy/sell rates of the local banks, from bank.uz), `/crypto` (CoinGecko, optional: off unless `CRYPTO_ENABLED=true`). Weather and crypto are cached; bank rates are loaded once a day (08:00) and shown with their update time. Each command can be used once per minute per group. | ✅ |
| **Scheduled posts** | Admins schedule daily weather, rates or crypto posts, or a custom text announcement, at a time in the group's timezone. | ✅ |
| **Taxi-bot promotion** | A short description of the taxi bot and its link are added to the bottom of **every** message the bot sends. | via `.env` |

Admins switch features on and off from an inline panel (`/settings`). Settings are
stored separately for each group.

The bot speaks Uzbek (Latin script). All user-facing text is kept in `app/texts.py`.

## Commands

**Owner only (private chat, `OWNER_IDS` in `.env`):** `/promo` shows and changes the taxi promo footer (`on`, `off`, `text`, `url`, `link`, `reset`). Group admins cannot.

**All members:** `/weather` (`/obhavo`), `/rates` (`/kurs`), `/crypto` (`/kripto`, only if `CRYPTO_ENABLED=true`), `/help`

**Admins only.** When a non-admin uses these, the bot ignores them silently:

| Command | Purpose |
|---|---|
| `/settings` | Inline panel to toggle the four features |
| `/setwelcome <text>` | Set the welcome text, or reply to a message with `/setwelcome`. Formatting is kept. Placeholders: `{name}`, `{group}` |
| `/welcome`, `/resetwelcome` | Preview the welcome text, or restore the default |
| `/welcomettl <minutes>` | Delete the welcome after N minutes (`0` keeps it) |
| `/setcity <name>` | City used for weather. Also sets the group's timezone |
| `/settz <IANA tz>` | Timezone used for schedules, e.g. `Asia/Tashkent` |
| `/addpost 08:00 weather\|rates\|crypto` | Daily data post (`crypto` only if `CRYPTO_ENABLED=true`) |
| `/addpost 18:30 text <message>` | Daily text announcement |
| `/posts`, `/delpost <id>` | List schedules (with delete buttons), or delete one |

The bot's replies to admin commands, and the commands themselves, are deleted after
about two minutes so the chat stays clean.

## Setup

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. `cp .env.example .env` and set `BOT_TOKEN`. Set `TAXI_BOT_URL` once the taxi bot
   exists. Until then the footer is left off.
3. Run the bot:

   ```bash
   docker compose up -d --build
   ```

   Or without Docker:

   ```bash
   python -m venv .venv && . .venv/bin/activate
   pip install -e ".[dev]"
   python -m app
   ```

4. Add the bot to a group and make it an **admin** with the *Delete messages* right.
   Admin status is required to delete service messages and to receive member-join
   updates.

### Bank rates

`/rates` ranks the banks listed in `RATE_BANKS` for each currency in `CURRENCIES` (default:
USD, RUB, KZT), in two lists: the best rates for selling the currency to a bank (highest bank
buy rate first) and for buying it from a bank (lowest bank sell rate first). Each entry is the bank's page name on bank.uz, i.e.
`https://bank.uz/uz/currency/bank/<name>`. The pages are loaded once a day at
`RATES_REFRESH_TIME`, stored in SQLite and shown with "Yangilangan: date time".

```env
RATE_BANKS=nbu,xalq-bank,agrobank,hamkorbank,invest-finance-bank,universalbank,aloqabank
CURRENCIES=USD,RUB,KZT
RATES_REGION=Beshariq
RATES_REFRESH_TIME=08:00
```

Supported currencies: USD, EUR, RUB, KZT.

### Taxi-bot footer

```env
TAXI_BOT_URL=https://t.me/your_taxi_bot
TAXI_BOT_TEXT=🚕 Taksi kerakmi? Tez, qulay va arzon — bir zumda buyurtma bering:
TAXI_BOT_LINK_TEXT=Taksi chaqirish
```

The footer is applied in one place: a request middleware on the bot session
(`app/services/promo.py`). Every message or caption the bot sends or edits gets it, so
a new feature cannot leave it out. It never breaks a message: the footer is skipped
when it would go over Telegram's length limit, or when the message isn't HTML.

## Architecture

```
app/
├── main.py              # composition root: builds services, wires the dispatcher
├── config.py            # typed settings from env (.env)
├── texts.py             # all user-facing strings
├── middlewares.py       # injects per-group settings into handlers
├── db/                  # SQLite (aiosqlite): schema migrations, models, repositories
├── handlers/            # thin aiogram routers: parse input → call services → reply
├── filters/             # IsGroupAdmin (cached admin lookup, anonymous admins)
├── keyboards/           # inline keyboards + typed callback data
└── services/
    ├── providers/       # weather / currency / crypto: fetch → parse → format
    ├── scheduler.py     # minute-tick daily-post scheduler (no external deps)
    ├── welcome.py       # batched welcomes
    ├── promo.py         # taxi footer request middleware
    ├── admins.py        # admin-list cache
    ├── http.py          # shared aiohttp session + single-flight TTL cache
    └── tasks.py         # background tasks, delayed deletion
```

**Adding a new data source** (for example gold or fuel prices):

1. Write a provider class with a `title` and an `async render(chat) -> str` method.
2. Add a `PostKind`.
3. Register the provider in `build_content_service()`.
4. Add a command alias in `texts.POST_KIND_ALIASES`.

The info commands and the scheduler pick it up automatically.

### Resource efficiency

- **Only the update types the bot handles are subscribed**: `message`,
  `callback_query`, `chat_member` and `my_chat_member`. Ordinary chatter matches no
  handler and is dropped before any middleware or DB access.
- **Group settings are cached in memory** with write-through to SQLite, so the hot path
  does no DB reads.
- **Admin lists are cached** per group for 10 minutes, and the cache is cleared when the
  bot sees a promotion or demotion.
- **External data is cached** (weather 15 min, crypto 5 min; bank rates once a day at 08:00, saved in SQLite so a restart does not reload them) with
  single-flight loading. When 50 groups get an 08:00 weather post, there is at most one
  upstream request per city.
- **Bursts are absorbed.** Join floods produce one welcome message. Info commands have a
  per-group cooldown. Scheduled sends are paced and handle `RetryAfter`.
- **SQLite in WAL mode with a single connection.** There is no database server to run.
  It idles at roughly 40–60 MB RAM.

All data sources are free and need no API keys: Open-Meteo, bank.uz and CoinGecko.

## Development

```bash
pip install -e ".[dev]"
pytest          # unit and end-to-end handler tests (fake Bot API, no network)
ruff check . && ruff format --check .
```

The end-to-end tests send real `Update` objects through the production dispatcher and
check the Bot API calls it makes. They cover service-message deletion, batched
welcomes, the footer, admin permissions, settings toggles, cooldowns, and schedule
creation and delivery. Unit tests cover the parsers, the repositories (including
group-to-supergroup migration), the scheduler's timing and the cache.
