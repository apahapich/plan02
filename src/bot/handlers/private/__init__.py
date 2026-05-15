"""Routers for private-chat handlers (1-on-1 DMs with the bot).

The router exported here is currently empty; concrete handlers (``/start``,
profile, wallet, deal wizard, ...) will be attached in subsequent tasks
of Phase 0 and Phase 1.
"""

from aiogram import Router

router = Router(name="private")

__all__ = ["router"]
