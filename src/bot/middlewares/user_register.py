"""Middleware that registers / refreshes the Telegram user on every update.

This middleware is the single place in the bot where the application
bootstraps domain state for an incoming Telegram user. For each update
that carries a real (non-bot) user it:

1. Opens an :class:`AsyncSession` via :func:`src.db.session.async_session`.
2. Builds the service stack
   (:class:`UserRepository` + :class:`WalletRepository` ->
   :class:`UserService`).
3. Wraps the aiogram ``User`` object into a :class:`TelegramUserData`
   DTO (the service layer must not know anything about aiogram types).
4. Calls :meth:`UserService.register_or_update_user` to idempotently
   create / refresh the ``users`` row and ensure a ``wallets`` row
   exists.
5. Pushes useful context into the handler ``data`` dict
   (``db_session``, ``user_service``, ``current_user``,
   ``current_wallet``, ``user_registration``) so downstream handlers
   can stay thin.
6. Commits on success, rolls back on any handler exception, and lets
   :func:`async_session` close the session in either case.

Updates without an associated user (rare service updates) and bot
users (other bots talking to ours) are passed through untouched -
they never reach the database layer.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject
from aiogram.types import User as AiogramUser

from src.core.repositories.user_repo import UserRepository
from src.core.repositories.wallet_repo import WalletRepository
from src.core.services.user_service import TelegramUserData, UserService
from src.db.session import async_session


class UserRegisterMiddleware(BaseMiddleware):
    """Idempotently register the Telegram user before each handler call.

    Registered as an outer middleware on the :class:`Dispatcher`'s
    ``update`` observer; aiogram's built-in ``UserContextMiddleware``
    runs first and populates ``data["event_from_user"]`` for us.
    """

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        """Run the registration flow around the wrapped handler.

        Args:
            handler: The next middleware / handler in the chain.
            event: The raw Telegram event object (``Update``, ``Message``,
                ``CallbackQuery``, ...).
            data: aiogram-managed context dict; we both read
                ``event_from_user`` from it and write registration
                results back into it.

        Returns:
            Whatever the wrapped handler returns. If no real user is
            attached to the event, the handler is invoked with ``data``
            unchanged.
        """
        tg_user: AiogramUser | None = data.get("event_from_user")

        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        async with async_session() as session:
            user_repo = UserRepository(session)
            wallet_repo = WalletRepository(session)
            service = UserService(user_repo=user_repo, wallet_repo=wallet_repo)

            payload = TelegramUserData(
                user_id=tg_user.id,
                username=tg_user.username,
                first_name=tg_user.first_name,
                last_name=tg_user.last_name,
                language_code=tg_user.language_code,
                is_premium=bool(getattr(tg_user, "is_premium", False)),
                referrer_id=None,
            )

            result = await service.register_or_update_user(payload)

            data["db_session"] = session
            data["user_service"] = service
            data["current_user"] = result.user
            data["current_wallet"] = result.wallet
            data["user_registration"] = result

            try:
                response = await handler(event, data)
            except Exception:
                await session.rollback()
                raise

            await session.commit()
            return response


__all__ = ["UserRegisterMiddleware"]
