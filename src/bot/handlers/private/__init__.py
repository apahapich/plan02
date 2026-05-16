"""Routers for private-chat handlers (1-on-1 DMs with the bot).

Sub-routers for each handler module are included here.  The ``private``
router is then attached to the root router by :func:`src.bot.routers.create_router`.

Order matters: ``start`` is included first so that ``/start`` keeps
priority over the deal-wizard's generic ``F.data == ...`` callback
filters.
"""

from aiogram import Router

from src.bot.handlers.private import deal_wizard, start

router = Router(name="private")
router.include_router(start.router)
router.include_router(deal_wizard.router)

__all__ = ["router"]
