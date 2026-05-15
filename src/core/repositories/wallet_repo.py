"""Repository for :class:`~src.core.models.wallet.Wallet` (``wallets`` table).

Like :class:`~src.core.repositories.user_repo.UserRepository`, this module
is the *only* layer that talks to the SQLAlchemy session for the
``wallets`` table. It knows **how** to fetch and create wallet rows but
intentionally knows nothing about the *meaning* of those rows - balance
arithmetic, deposit / withdraw / hold / release semantics, double-entry
bookkeeping against ``transactions``, etc. all live in
:mod:`src.core.services.wallet_service` (to be implemented in Phase 2).

Conventions used here:

* All methods are ``async``.
* The repository never commits; the surrounding unit of work
  (typically a service) owns transactions.
* :meth:`create_wallet` issues ``flush`` + ``refresh`` so that
  ``balance_usdt``, ``frozen_usdt``, ``created_at``, ``updated_at`` and
  the rest of the ``server_default`` columns are populated on the
  returned instance.
* :meth:`get_by_user_id_for_update` adds ``SELECT ... FOR UPDATE`` to the
  query so that subsequent balance updates inside the same transaction
  are protected from concurrent writes. On SQLite this clause is silently
  ignored, which is fine for our tests.
"""

from __future__ import annotations

from sqlalchemy import select

from src.core.models import Wallet
from src.core.repositories.base import BaseRepository


class WalletRepository(BaseRepository[Wallet]):
    """Domain-specific repository for user wallets."""

    async def get_by_user_id(self, user_id: int) -> Wallet | None:
        """Return the wallet for ``user_id`` or ``None`` if absent.

        Args:
            user_id: Telegram user id (also the wallet primary key).

        Returns:
            The matching :class:`Wallet`, or ``None`` if no row exists.
        """
        return await self.session.get(Wallet, user_id)

    async def get_by_user_id_for_update(self, user_id: int) -> Wallet | None:
        """Return the wallet locked with ``SELECT ... FOR UPDATE``.

        Intended for the money-mutating paths of the future
        ``WalletService``: take a row lock, read the balance, apply the
        delta, commit. On SQLite the ``FOR UPDATE`` clause is silently
        ignored, which is acceptable for unit tests.

        Args:
            user_id: Telegram user id.

        Returns:
            The matching :class:`Wallet`, or ``None`` if no row exists.
        """
        stmt = select(Wallet).where(Wallet.user_id == user_id).with_for_update()
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def create_wallet(self, user_id: int) -> Wallet:
        """Insert a fresh, zero-balanced wallet for ``user_id``.

        The caller is responsible for ensuring the referenced
        :class:`~src.core.models.user.User` already exists - the FK from
        ``wallets.user_id`` to ``users.id`` will otherwise fail on commit.
        All monetary columns are left to their ``server_default`` of ``0``;
        a ``flush`` + ``refresh`` populates them on the returned instance.

        Args:
            user_id: Telegram user id; becomes the wallet primary key.

        Returns:
            The freshly-inserted :class:`Wallet` with server defaults applied.
        """
        wallet = Wallet(user_id=user_id)
        self.session.add(wallet)
        await self.session.flush()
        await self.session.refresh(wallet)
        return wallet

    async def get_or_create_wallet(self, user_id: int) -> Wallet:
        """Return the existing wallet or create one on-the-fly.

        Convenience helper for code paths (registration, deeplink entry,
        admin views) that need a wallet to exist but don't care whether
        it already did. No commit is issued - the surrounding unit of
        work decides when to persist.

        Args:
            user_id: Telegram user id.

        Returns:
            An existing or newly-created :class:`Wallet`.
        """
        existing = await self.get_by_user_id(user_id)
        if existing is not None:
            return existing
        return await self.create_wallet(user_id)
