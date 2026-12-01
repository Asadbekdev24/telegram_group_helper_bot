"""Per-key cooldowns to stop members from spamming info commands."""

from __future__ import annotations

import time
from collections.abc import Hashable


class Cooldown:
    def __init__(self, seconds: float, max_keys: int = 10_000) -> None:
        self._seconds = seconds
        self._max_keys = max_keys
        self._until: dict[Hashable, float] = {}

    def hit(self, key: Hashable) -> bool:
        """Return True and start the cooldown if `key` is free; False if still cooling down."""
        now = time.monotonic()
        if self._until.get(key, 0.0) > now:
            return False
        if len(self._until) >= self._max_keys:
            self._until = {k: v for k, v in self._until.items() if v > now}
        self._until[key] = now + self._seconds
        return True
