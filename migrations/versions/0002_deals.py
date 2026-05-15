"""Create ``deals`` and ``deal_events`` tables.

Revision ID: 0002_deals
Revises: 0001_users_wallets
Create Date: 2026-05-16

This migration introduces the deal-related schema needed by Phase 1
of the project (deal-creation wizard). Two tables are added:

* ``deals`` - one row per deal between two Telegram users; uses a
  UUID primary key, a soft-delete pair (``is_deleted`` / ``deleted_at``
  / ``deleted_by_id``) and two PostgreSQL ``ENUM`` columns
  (``deal_creator_role``, ``deal_status``).
* ``deal_events`` - append-only audit log of state changes attached
  to a deal; carries an arbitrary ``JSONB`` payload.

Cross-dialect notes:

* The model layer (``src/core/models/deal.py``) intentionally avoids
  PostgreSQL-only constructs (``gen_random_uuid()``,
  ``CREATE EXTENSION pgcrypto``, automatic ``CREATE TYPE``) so that
  the in-memory SQLite tests can call ``Base.metadata.create_all``
  without errors. This migration, on the other hand, is
  PostgreSQL-only by contract (production DB) and therefore does
  use the native ``UUID``, ``ENUM`` and ``JSONB`` types directly.
* No ``CREATE EXTENSION pgcrypto`` is added: UUIDs are generated
  Python-side in the application layer (``uuid.uuid4`` as the model
  default), which matches what the very first migration
  (``0001_users_wallets``) does and avoids requiring the extension
  in environments where it is unavailable.

Constraint and index names are spelled out explicitly to match the
metadata ``naming_convention`` defined in :mod:`src.db.base`
(``ix_<table>_<cols>``, ``uq_<table>_<cols>``, ``ck_<table>_<name>``,
``fk_<table>_<col>_<ref>``, ``pk_<table>``).

Author note: written by hand against the ORM models and
``docs/02_database_schema.md`` because a local PostgreSQL instance was
not available at the time of writing, so ``alembic --autogenerate``
could not be used.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_deals"
down_revision: str | Sequence[str] | None = "0001_users_wallets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


deal_creator_role_enum = postgresql.ENUM(
    "buyer",
    "seller",
    name="deal_creator_role",
    create_type=False,
)
"""PostgreSQL ENUM type for ``deals.creator_role``.

``create_type=False`` keeps SQLAlchemy from emitting an extra
``CREATE TYPE`` when the type is referenced inside ``op.create_table``;
the type is created (and dropped) explicitly by this migration.
"""

deal_status_enum = postgresql.ENUM(
    "draft",
    "pending_partner",
    "accepted",
    "in_progress",
    "completed",
    "disputed",
    "cancelled",
    "expired",
    name="deal_status",
    create_type=False,
)
"""PostgreSQL ENUM type for ``deals.status`` - same lifecycle values
as :class:`src.core.models.deal.DealStatus`.
"""


def upgrade() -> None:
    """Create the two enum types, then ``deals`` and ``deal_events``."""
    bind = op.get_bind()
    deal_creator_role_enum.create(bind, checkfirst=True)
    deal_status_enum.create(bind, checkfirst=True)

    op.create_table(
        "deals",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "creator_id",
            sa.BigInteger(),
            nullable=False,
        ),
        sa.Column(
            "partner_id",
            sa.BigInteger(),
            nullable=True,
        ),
        sa.Column(
            "creator_role",
            deal_creator_role_enum,
            nullable=False,
        ),
        sa.Column(
            "amount_usdt",
            sa.Numeric(20, 8),
            nullable=False,
        ),
        sa.Column(
            "commission_pct",
            sa.Numeric(5, 2),
            nullable=False,
            server_default=sa.text("3.00"),
        ),
        sa.Column(
            "creator_commission_share",
            sa.Numeric(5, 2),
            nullable=False,
        ),
        sa.Column(
            "terms",
            sa.Text(),
            nullable=False,
        ),
        sa.Column(
            "status",
            deal_status_enum,
            nullable=False,
            server_default=sa.text("'pending_partner'"),
        ),
        sa.Column(
            "deeplink_token",
            sa.Text(),
            nullable=False,
        ),
        sa.Column(
            "expires_at",
            sa.DateTime(timezone=True),
            nullable=False,
        ),
        sa.Column(
            "accepted_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "cancelled_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "cancellation_reason",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "is_deleted",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "deleted_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "deleted_by_id",
            sa.BigInteger(),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "amount_usdt > 0",
            name="amount_usdt_positive",
        ),
        sa.ForeignKeyConstraint(
            ["creator_id"],
            ["users.id"],
            name="fk_deals_creator_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["partner_id"],
            ["users.id"],
            name="fk_deals_partner_id_users",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by_id"],
            ["users.id"],
            name="fk_deals_deleted_by_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_deals"),
        sa.UniqueConstraint(
            "deeplink_token",
            name="uq_deals_deeplink_token",
        ),
    )
    op.create_index(
        "ix_deals_creator_id_status",
        "deals",
        ["creator_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_deals_partner_id_status",
        "deals",
        ["partner_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_deals_status_expires_at",
        "deals",
        ["status", "expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_deals_created_at",
        "deals",
        ["created_at"],
        unique=False,
    )

    op.create_table(
        "deal_events",
        sa.Column(
            "id",
            sa.BigInteger(),
            nullable=False,
            autoincrement=True,
        ),
        sa.Column(
            "deal_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "actor_id",
            sa.BigInteger(),
            nullable=True,
        ),
        sa.Column(
            "event_type",
            sa.Text(),
            nullable=False,
        ),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["deal_id"],
            ["deals.id"],
            name="fk_deal_events_deal_id_deals",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
            name="fk_deal_events_actor_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_deal_events"),
    )
    op.create_index(
        "ix_deal_events_deal_id_created_at",
        "deal_events",
        ["deal_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop ``deal_events`` and ``deals`` together with their enums."""
    op.drop_index(
        "ix_deal_events_deal_id_created_at",
        table_name="deal_events",
    )
    op.drop_table("deal_events")

    op.drop_index("ix_deals_created_at", table_name="deals")
    op.drop_index("ix_deals_status_expires_at", table_name="deals")
    op.drop_index("ix_deals_partner_id_status", table_name="deals")
    op.drop_index("ix_deals_creator_id_status", table_name="deals")
    op.drop_table("deals")

    bind = op.get_bind()
    deal_status_enum.drop(bind, checkfirst=True)
    deal_creator_role_enum.drop(bind, checkfirst=True)
