"""Compose the application's root :class:`Router`.

The root router wires together the three top-level handler packages -
:mod:`src.bot.handlers.private`, :mod:`src.bot.handlers.group` and
:mod:`src.bot.handlers.admin`. All three currently export an empty
:class:`Router`; concrete handlers (``/start``, deal wizard, reputation
parser, admin menu) will be attached in later tasks. The factory shape
``create_router() -> Router`` lets tests and alternative entry points
build a fresh router tree without relying on module-level state.
"""

from __future__ import annotations

from aiogram import Router

from src.bot.handlers.admin import router as admin_router
from src.bot.handlers.group import router as group_router
from src.bot.handlers.private import router as private_router


def create_router() -> Router:
    """Return a freshly composed root :class:`Router`.

    The order in which sub-routers are included is the order in which
    aiogram will look for a matching handler. We put private chats
    first because they carry the bulk of user-facing flows, group
    chats second (reputation parser), admin last (rarely fires).

    Returns:
        A new :class:`Router` named ``"root"`` with the private, group
        and admin handler routers already attached.
    """
    root = Router(name="root")
    root.include_router(private_router)
    root.include_router(group_router)
    root.include_router(admin_router)
    return root


__all__ = ["create_router"]
