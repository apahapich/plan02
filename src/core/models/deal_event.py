"""ORM model for the ``deal_events`` table.

The :class:`DealEvent` model is an append-only audit log of every
status / state change that happens to a :class:`~src.core.models.deal.Deal`
(creation, partner joined, accepted, disputed, resolved, completed,
cancelled, ...). It is written by the deal service in the same DB
transaction that mutates the deal itself, so the log is always
consistent with the current ``deals.status``.

Cross-dialect notes (kept in sync with ``CLAUDE.md``):

* ``deal_id`` uses :class:`sqlalchemy.Uuid` so it can be linked to
  :attr:`Deal.id` on both PostgreSQL (native ``UUID``) and SQLite
  (``CHAR(32)``) without changes.
* ``payload`` uses a generic :class:`sqlalchemy.JSON` type with a
  PostgreSQL ``JSONB`` variant. On PostgreSQL the column is stored
  as ``JSONB`` (efficient queries, indexes, operators); on SQLite it
  falls back to ``TEXT`` with JSON serialization, which keeps
  ``Base.metadata.create_all`` happy in the test-suite.
* ``id`` is declared as ``BigInteger().with_variant(Integer(),
  "sqlite")``. PostgreSQL keeps the ``BIGSERIAL`` semantics expected
  by ``docs/02_database_schema.md``; SQLite needs ``INTEGER PRIMARY
  KEY`` (the rowid alias) for autoincrement to actually fire, since
  ``BIGINT PRIMARY KEY`` is not promoted to a rowid alias and would
  raise ``NOT NULL constraint failed`` on insert in the test-suite.
  The Alembic migration uses ``BigInteger`` unconditionally (it only
  targets PostgreSQL).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from src.db.base import Base

DEAL_EVENT_PAYLOAD_TYPE = JSON().with_variant(JSONB(), "postgresql")
"""SQLAlchemy type for the ``payload`` column.

PostgreSQL gets ``JSONB``; every other dialect (in practice: SQLite
in tests) falls back to the generic ``JSON`` (stored as ``TEXT``).
"""


class DealEvent(Base):
    """Append-only event log for a :class:`Deal`.

    Attributes:
        id: ``BIGSERIAL`` primary key.
        deal_id: UUID of the parent deal, FK ``deals.id``,
            ``ON DELETE CASCADE`` so events disappear if the parent
            row is ever physically removed (deals are normally
            soft-deleted, so this is mostly a safety net).
        actor_id: Telegram ``user_id`` of the user who triggered the
            event, NULL for system-generated events (e.g. timeout
            expiration). FK ``users.id``, ``ON DELETE SET NULL``.
        event_type: Short string code, e.g. ``created``,
            ``partner_joined``, ``accepted``, ``disputed``,
            ``resolved``, ``completed``, ``cancelled``.
        payload: Optional structured payload (old/new status, diff,
            free-form context). ``JSONB`` on PostgreSQL.
        created_at: Insert timestamp, defaults to ``now()``.
    """

    __tablename__ = "deal_events"

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer(), "sqlite"),
        primary_key=True,
        autoincrement=True,
    )

    deal_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("deals.id", ondelete="CASCADE"),
        nullable=False,
    )

    actor_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    event_type: Mapped[str] = mapped_column(Text, nullable=False)

    payload: Mapped[dict[str, Any] | None] = mapped_column(
        DEAL_EVENT_PAYLOAD_TYPE,
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )

    __table_args__ = (
        Index(
            "ix_deal_events_deal_id_created_at",
            "deal_id",
            "created_at",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"<DealEvent id={self.id} deal_id={self.deal_id} "
            f"event_type={self.event_type!r}>"
        )
