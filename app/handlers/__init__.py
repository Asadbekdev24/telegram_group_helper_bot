"""Router assembly. Order matters: the first matching handler wins."""

from __future__ import annotations

from aiogram import Router

from app.handlers import (
    admin_settings,
    common,
    info,
    members,
    owner,
    schedules,
    service_messages,
)


def build_root_router() -> Router:
    root = Router(name="root")
    root.include_routers(
        service_messages.router,  # cheapest and most frequent first
        members.router,
        owner.router,
        common.router,
        admin_settings.router,
        schedules.router,
        info.router,
    )
    return root
