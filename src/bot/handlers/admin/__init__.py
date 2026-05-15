"""Routers for admin-only handlers (``/admin`` menu, moderation, ...).

The router exported here is currently empty; concrete handlers will be
attached in Phase 5 (admin panel).
"""

from aiogram import Router

router = Router(name="admin")

__all__ = ["router"]
