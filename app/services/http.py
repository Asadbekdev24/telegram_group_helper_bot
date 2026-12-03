"""Shared HTTP client and a small async TTL cache for external data sources."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Generic, TypeVar

import aiohttp

logger = logging.getLogger(__name__)

T = TypeVar("T")


class DataSourceError(Exception):
    """An external data source failed or returned something unusable."""


class HttpClient:
    """One aiohttp session for the whole process (connection pooling, keep-alive)."""

    def __init__(self, timeout: float) -> None:
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._session: aiohttp.ClientSession | None = None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=self._timeout,
                headers={"User-Agent": "group-helper-bot/1.0"},
            )
        return self._session

    async def _request(
        self,
        url: str,
        params: dict[str, Any] | None,
        headers: dict[str, str] | None,
        total_timeout: float | None,
        read: Callable[[aiohttp.ClientResponse], Awaitable[Any]],
    ) -> Any:
        extra: dict[str, Any] = {}
        if total_timeout is not None:
            extra["timeout"] = aiohttp.ClientTimeout(total=total_timeout)
        try:
            async with self._get_session().get(
                url, params=params, headers=headers, **extra
            ) as resp:
                resp.raise_for_status()
                return await read(resp)
        except (aiohttp.ClientError, TimeoutError, ValueError) as exc:
            logger.warning("HTTP GET %s failed: %r", url, exc)
            raise DataSourceError(str(exc)) from exc

    async def get_json(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        total_timeout: float | None = None,
    ) -> Any:
        return await self._request(
            url, params, headers, total_timeout, lambda r: r.json(content_type=None)
        )

    async def get_text(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        total_timeout: float | None = None,
    ) -> str:
        return await self._request(url, params, headers, total_timeout, lambda r: r.text())

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()


class TTLCache(Generic[T]):
    """Async memoisation with expiry and single-flight loading.

    When many groups ask for the same data at once (e.g. every scheduled 08:00 weather
    post), only one upstream request is made and the others await its result.
    """

    def __init__(self, ttl: float, max_items: int = 256) -> None:
        self._ttl = ttl
        self._max_items = max_items
        self._data: dict[Any, tuple[float, T]] = {}
        self._locks: dict[Any, asyncio.Lock] = {}

    async def get(self, key: Any, loader: Callable[[], Awaitable[T]]) -> T:
        hit = self._fresh(key)
        if hit is not None:
            return hit[1]
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            hit = self._fresh(key)
            if hit is not None:
                return hit[1]
            value = await loader()
            if len(self._data) >= self._max_items:
                self._evict()
            self._data[key] = (time.monotonic() + self._ttl, value)
            return value

    def _fresh(self, key: Any) -> tuple[float, T] | None:
        item = self._data.get(key)
        if item is not None and item[0] > time.monotonic():
            return item
        return None

    def _evict(self) -> None:
        now = time.monotonic()
        for key in [k for k, (exp, _) in self._data.items() if exp <= now]:
            self._data.pop(key, None)
            self._locks.pop(key, None)
        while len(self._data) >= self._max_items:
            oldest = min(self._data, key=lambda k: self._data[k][0])
            self._data.pop(oldest, None)
            self._locks.pop(oldest, None)
