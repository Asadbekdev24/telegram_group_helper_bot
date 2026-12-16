"""Custom aiogram filters."""

from app.filters.admin import IsGroupAdmin
from app.filters.owner import IsOwner

__all__ = ["IsGroupAdmin", "IsOwner"]
