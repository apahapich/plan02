"""Routers for group-chat handlers (reputation parser, profile-info command, ...).

The router exported here is currently empty; concrete handlers will be
attached in Phase 3 (reputation system).
"""

from aiogram import Router

router = Router(name="group")

__all__ = ["router"]
