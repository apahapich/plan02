"""Stub :class:`ThrottleMiddleware` for the future Redis rate-limiter.

The full design lives in ``docs/08_security.md`` ("Rate limiting"):
per-user limits keyed in Redis (general 30/min, deal-creation 5/h,
withdrawals 5/day, reputation 20/h, etc.). Implementing that requires
a Redis client, key schema and limit table - none of which belong in
Phase 0. For now the middleware exists as a transparent pass-through
so that :func:`src.bot.loader.create_dispatcher` can already wire it
into the chain in the correct order, and so that future tasks have
exactly one place to plug the real limiter into.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject


class ThrottleMiddleware(BaseMiddleware):
    """Pass-through placeholder for the future Redis-backed rate-limiter.

    The real implementation will reject (silently drop or reply with
    "Too many requests") requests that exceed per-action limits. Until
    then every update flows straight through.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        """Invoke the next middleware / handler without throttling.

        Args:
            handler: The next middleware / handler in the chain.
            event: The Telegram event object.
            data: aiogram-managed context dict.

        Returns:
            Whatever the wrapped handler returns.
        """
        # TODO(security): implement Redis-backed rate limits per docs/08_security.md.
        return await handler(event, data)


__all__ = ["ThrottleMiddleware"]
