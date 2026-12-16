"""Content providers: each turns an external data source into a ready-to-send message.

To add a new source (e.g. gold or fuel prices): implement a class with a `title` attribute
and an `async render(chat) -> str` method, add a `PostKind`, and register it in
`app.main.build_content_service`. Commands and the scheduler pick it up automatically.
"""

from __future__ import annotations

from typing import Protocol

from app.db.models import ChatSettings, PostKind
from app.services.http import DataSourceError


class ContentProvider(Protocol):
    title: str

    async def render(self, chat: ChatSettings) -> str: ...


class ContentService:
    def __init__(self, providers: dict[PostKind, ContentProvider]) -> None:
        self._providers = providers

    @property
    def kinds(self) -> list[PostKind]:
        return list(self._providers)

    def title(self, kind: PostKind) -> str:
        if kind is PostKind.TEXT:
            return "Matnli e'lon"
        provider = self._providers.get(kind)
        # A schedule saved while a source was enabled must still be listable after it is off.
        return provider.title if provider else f"{kind.value} (o'chirilgan)"

    async def render(self, kind: PostKind, chat: ChatSettings, payload: str | None = None) -> str:
        """Render content. Raises `DataSourceError` if the upstream source is unavailable."""
        if kind is PostKind.TEXT:
            if not payload:
                raise DataSourceError("Empty text post")
            return payload
        provider = self._providers.get(kind)
        if provider is None:
            raise DataSourceError(f"No provider registered for {kind}")
        return await provider.render(chat)


__all__ = ["ContentProvider", "ContentService", "DataSourceError"]
