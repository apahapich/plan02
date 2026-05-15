"""ORM model for the ``deals`` table.

The :class:`Deal` model represents a single escrow-style deal between two
Telegram users (a creator and a partner). Domain operations
(creation wizard, status transitions, finalization, expiration, ...)
live in :mod:`src.core.services.deal_service` (added in a later phase);
this module only describes the persistent shape of a deal record.

Cross-dialect notes (kept in sync with the rule "ORM must not break
SQLite tests" from ``CLAUDE.md``):

* The primary key uses :class:`sqlalchemy.Uuid` (generic UUID type).
  On PostgreSQL it is realized as native ``UUID``, on SQLite as
  ``CHAR(32)``. UUID values are generated Python-side via
  :func:`uuid.uuid4` (no ``server_default=gen_random_uuid()``) so that
  ``Base.metadata.create_all()`` against an in-memory SQLite database
  used by the test-suite does not require the PostgreSQL ``pgcrypto``
  extension.
* The two enum columns (``creator_role``, ``status``) use
  :class:`sqlalchemy.Enum` configured with ``values_callable`` so that
  the values stored in the database are the lower-case strings
  defined by :class:`DealCreatorRole` / :class:`DealStatus`
  (e.g. ``"pending_partner"``), not the Python enum member names.
  ``create_type=False`` keeps SQLAlchemy from emitting an implicit
  ``CREATE TYPE`` on PostgreSQL during ``metadata.create_all`` -
  the Alembic migration creates the enum types explicitly. On SQLite
  the column is rendered as ``VARCHAR`` with a ``CHECK`` constraint.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base


class DealCreatorRole(StrEnum):
    """Role of the creator in a deal.

    The deal partner always plays the opposite role: if the creator
    is the buyer, the partner is the seller, and vice versa.
    """

    BUYER = "buyer"
    SELLER = "seller"


class DealStatus(StrEnum):
    """Lifecycle status of a deal.

    See ``docs/02_database_schema.md`` and ``docs/03_deal_wizard.md``
    for the meaning of each value:

    * ``draft`` - reserved for future flows; the current wizard keeps
      drafts in Redis (FSM) and never persists them with this status.
    * ``pending_partner`` - finalized by the creator, waiting for the
      partner to accept via deeplink.
    * ``accepted`` - partner joined and confirmed.
    * ``in_progress`` - one of the obligations was confirmed by a side.
    * ``completed`` - successfully finished, funds transferred.
    * ``disputed`` - arbitration is currently in progress.
    * ``cancelled`` - cancelled by a participant or by the arbitrator.
    * ``expired`` - the partner-acceptance timer ran out.
    """

    DRAFT = "draft"
    PENDING_PARTNER = "pending_partner"
    ACCEPTED = "accepted"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    DISPUTED = "disputed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


_DEAL_CREATOR_ROLE_ENUM = sa.Enum(
    DealCreatorRole,
    name="deal_creator_role",
    values_callable=lambda enum_cls: [member.value for member in enum_cls],
    native_enum=True,
    create_type=False,
)
"""SQLAlchemy enum type for ``deals.creator_role``.

The Alembic migration is responsible for issuing ``CREATE TYPE`` on
PostgreSQL; here ``create_type=False`` prevents
``Base.metadata.create_all`` from doing it implicitly.
"""

_DEAL_STATUS_ENUM = sa.Enum(
    DealStatus,
    name="deal_status",
    values_callable=lambda enum_cls: [member.value for member in enum_cls],
    native_enum=True,
    create_type=False,
)
"""SQLAlchemy enum type for ``deals.status``.

See note on :data:`_DEAL_CREATOR_ROLE_ENUM` for ``create_type=False``.
"""


class Deal(Base):
    """A deal between two Telegram users.

    Attributes:
        id: UUID primary key. Generated Python-side via
            :func:`uuid.uuid4` to keep the model SQLite-friendly.
        creator_id: Telegram ``user_id`` of the user who started the
            wizard. FK to ``users.id``, NOT NULL.
        partner_id: Telegram ``user_id`` of the user who joined via
            deeplink, NULL until acceptance. FK to ``users.id``.
        creator_role: Whether the creator is the buyer or the seller.
        amount_usdt: Total deal amount in USDT, ``NUMERIC(20, 8)``,
            strictly positive (CHECK constraint).
        commission_pct: Service commission percentage frozen at the
            moment of creation (default ``3.00``).
        creator_commission_share: Share of the commission paid by the
            creator (in percent, e.g. ``0``, ``25``, ``50``, ``75``,
            ``100``); the partner pays ``100 - creator_commission_share``.
        terms: Free-form deal terms agreed upon by both sides.
        status: Lifecycle status; see :class:`DealStatus`.
        deeplink_token: Unique token used in the bot deeplink
            ``/start deal_<token>``.
        expires_at: When the auto-cancel timer fires
            (``created_at + DEAL_TIMEOUT_MINUTES``).
        accepted_at: When the partner accepted, NULL until then.
        completed_at: When the deal was successfully finished.
        cancelled_at: When the deal was cancelled / expired.
        cancellation_reason: Free-form reason for cancellation.
        is_deleted: Soft-delete flag - never physically delete deals.
        deleted_at: When the soft-delete happened.
        deleted_by_id: Admin who soft-deleted, FK ``users.id``
            ``ON DELETE SET NULL``.
        created_at: Insert timestamp.
        updated_at: Auto-refreshed timestamp on every ``UPDATE``.
    """

    __tablename__ = "deals"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )

    creator_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=False,
    )
    partner_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id"),
        nullable=True,
    )

    creator_role: Mapped[DealCreatorRole] = mapped_column(
        _DEAL_CREATOR_ROLE_ENUM,
        nullable=False,
    )

    amount_usdt: Mapped[Decimal] = mapped_column(
        Numeric(20, 8),
        nullable=False,
    )
    commission_pct: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        server_default=sa.text("3.00"),
    )
    creator_commission_share: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
    )

    terms: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[DealStatus] = mapped_column(
        _DEAL_STATUS_ENUM,
        nullable=False,
        server_default=sa.text("'pending_partner'"),
    )

    deeplink_token: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        unique=True,
    )

    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_deleted: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=sa.text("false"),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    deleted_by_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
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
        CheckConstraint("amount_usdt > 0", name="amount_usdt_positive"),
        Index("ix_deals_creator_id_status", "creator_id", "status"),
        Index("ix_deals_partner_id_status", "partner_id", "status"),
        Index("ix_deals_status_expires_at", "status", "expires_at"),
        Index("ix_deals_created_at", "created_at"),
    )

    def __repr__(self) -> str:
        return (
            f"<Deal id={self.id} status={self.status} "
            f"amount_usdt={self.amount_usdt}>"
        )
