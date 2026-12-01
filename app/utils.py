"""Small pure helpers (no I/O) shared by handlers."""

from __future__ import annotations

import re

from aiogram.types import Message

_TIME_RE = re.compile(r"^([01]?\d|2[0-3])[:.]([0-5]\d)$")


def parse_hhmm(value: str) -> str | None:
    """Normalise "8:00", "08.00", "08:00" -> "08:00"; return None if invalid."""
    match = _TIME_RE.match(value.strip())
    if not match:
        return None
    return f"{int(match.group(1)):02d}:{match.group(2)}"


def command_args_html(message: Message, skip: int = 0) -> str:
    """Return the text after the command (and `skip` further words) with the user's
    formatting preserved as HTML.

    `Message.html_text` converts Telegram entities (bold, links, ...) to HTML, so admins can
    format their welcome/post text with the normal Telegram editor and it stays safe to send.
    """
    html = message.html_text or ""
    parts = html.split(maxsplit=1 + skip)
    return parts[1 + skip].strip() if len(parts) > 1 + skip else ""


def split_args(message: Message, maxsplit: int = -1) -> list[str]:
    text = message.text or ""
    parts = text.split(maxsplit=1)
    if len(parts) < 2:
        return []
    return parts[1].split(maxsplit=maxsplit) if maxsplit >= 0 else parts[1].split()
