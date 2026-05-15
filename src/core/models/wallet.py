"""ORM model for the ``wallets`` table.

The :class:`Wallet` model holds the USDT balance of a single user.
There is a strict one-to-one mapping with :class:`~src.core.models.user.User`
- the primary key of ``wallets`` is the user id itself.

Money rules (see ``CLAUDE.md`` and ``docs/02_database_schema.md``):
    * Currency: USDT only.
    * Numeric column type: ``NUMERIC(20, 8)``.
    * Python-side type: :class:`decimal.Decimal` (never ``float``).
    * All amounts must stay non-negative; check constraints enforce this
      at the database level.

This module is intentionally free of business logic: domain operations
(deposit, withdraw, hold, release, ...) live in
:mod:`src.core.services.wallet_service` and always go through a
transaction that also writes to ``transactions``.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base

USDT_NUMERIC = Numeric(20, 8)
"""Shared numeric type for all USDT amounts (8 decimal digits)."""


class Wallet(Base):
    """USDT wallet attached to a :class:`User` (one-to-one).

    Attributes:
        user_id: Owner ``user.id``. Primary key and FK to ``users.id``.
            Cascade-deletes with the user.
        balance_usdt: Currently available USDT, never negative.
        frozen_usdt: USDT locked in active deals (reserved for the
            future real escrow flow), never negative.
        total_deposited_usdt: Lifetime sum of successful deposits.
        total_withdrawn_usdt: Lifetime sum of successful withdrawals.
        created_at: When the wallet row was created.
        updated_at: Auto-updated on every UPDATE (``onupdate=now()``).
    """

    __tablename__ = "wallets"

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )

    balance_usdt: Mapped[Decimal] = mapped_column(
        USDT_NUMERIC,
        nullable=False,
        server_default=sa.text("0"),
    )
    frozen_usdt: Mapped[Decimal] = mapped_column(
        USDT_NUMERIC,
        nullable=False,
        server_default=sa.text("0"),
    )
    total_deposited_usdt: Mapped[Decimal] = mapped_column(
        USDT_NUMERIC,
        nullable=False,
        server_default=sa.text("0"),
    )
    total_withdrawn_usdt: Mapped[Decimal] = mapped_column(
        USDT_NUMERIC,
        nullable=False,
        server_default=sa.text("0"),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
        onupdate=sa.func.now(),
    )

    __table_args__ = (
        CheckConstraint("balance_usdt >= 0", name="balance_usdt_non_negative"),
        CheckConstraint("frozen_usdt >= 0", name="frozen_usdt_non_negative"),
        CheckConstraint(
            "total_deposited_usdt >= 0",
            name="total_deposited_usdt_non_negative",
        ),
        CheckConstraint(
            "total_withdrawn_usdt >= 0",
            name="total_withdrawn_usdt_non_negative",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<Wallet user_id={self.user_id} "
            f"balance_usdt={self.balance_usdt} frozen_usdt={self.frozen_usdt}>"
        )
