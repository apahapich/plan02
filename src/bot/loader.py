"""Factory functions for the :class:`Bot` and :class:`Dispatcher`.

Splitting these factories out of :mod:`src.bot.main` keeps the
entry-point thin and lets tests (and future webhook bootstraps)
construct the aiogram primitives in isolation, without launching
polling or webhooks.

The FSM storage stays at the default in-memory backend in Phase 0.
Redis-backed :class:`aiogram.fsm.storage.redis.RedisStorage` is added
when the deal-creation wizard lands, because that is the first flow
that actually needs persistence across restarts.
"""

from __future__ import annotations

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from src.bot.config import Settings
from src.bot.middlewares import ThrottleMiddleware, UserRegisterMiddleware
from src.bot.routers import create_router


def create_bot(settings: Settings) -> Bot:
    """Build a :class:`Bot` configured for HTML messages.

    Args:
        settings: Application settings. Only ``tg_bot_token`` is read
            from it here; the value is extracted via
            :meth:`SecretStr.get_secret_value` so it is never logged
            or serialised by accident.

    Returns:
        A new :class:`Bot` instance with ``parse_mode=HTML`` baked
        into :class:`DefaultBotProperties`.
    """
    return Bot(
        token=settings.tg_bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher() -> Dispatcher:
    """Build a :class:`Dispatcher` with middlewares and the root router.

    Wiring (outer middlewares execute outside-in, in registration
    order):

    1. :class:`ThrottleMiddleware` - placeholder for the Redis-backed
       rate-limiter; runs first so future throttled updates are
       rejected before any DB work happens.
    2. :class:`UserRegisterMiddleware` - opens a DB session, registers
       / refreshes the Telegram user and exposes the result via the
       handler ``data`` dict.
    3. Root :class:`Router` produced by :func:`create_router`, which
       chains the ``private`` / ``group`` / ``admin`` sub-routers.

    Returns:
        A configured :class:`Dispatcher`. The default in-memory FSM
        storage is used; this will be swapped for
        ``RedisStorage`` once the deal wizard is implemented.
    """
    # TODO(deal-wizard): switch FSM storage to RedisStorage when deal wizard starts.
    dp = Dispatcher()

    dp.update.outer_middleware(ThrottleMiddleware())
    dp.update.outer_middleware(UserRegisterMiddleware())

    dp.include_router(create_router())
    return dp


__all__ = ["create_bot", "create_dispatcher"]
