"""Routers for private-chat handlers (1-on-1 DMs with the bot).

Sub-routers for each handler module are included here.  The ``private``
router is then attached to the root router by :func:`src.bot.routers.create_router`.
"""

from aiogram import Router

from src.bot.handlers.private import start

router = Router(name="private")
router.include_router(start.router)

__all__ = ["router"]
