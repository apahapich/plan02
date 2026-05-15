"""Create ``users`` and ``wallets`` tables.

Revision ID: 0001_users_wallets
Revises:
Create Date: 2026-05-15

This is the very first migration of the project. It creates only the
two tables required to register users and hold their USDT balance.
Subsequent migrations add ``deals``, ``transactions``, ``reputation_*``
and the rest of the schema described in ``docs/02_database_schema.md``.

The constraint and index names below are intentionally hard-coded to
match the metadata naming convention defined in :mod:`src.db.base`
(``ix_<table>_<cols>``, ``fk_<table>_<col>_<ref>``, ``ck_<table>_<name>``,
``pk_<table>``). Keeping them stable across environments makes future
``alembic --autogenerate`` runs produce clean, minimal diffs.

Author note: the migration was written by hand against the ORM models
and ``docs/02_database_schema.md`` because a local PostgreSQL instance
was not available at the time of writing, so
``alembic revision --autogenerate`` could not be used.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_users_wallets"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``users`` and ``wallets`` (and supporting indexes / checks)."""
    op.create_table(
        "users",
        sa.Column(
            "id",
            sa.BigInteger(),
            nullable=False,
            autoincrement=False,
        ),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("first_name", sa.Text(), nullable=True),
        sa.Column("last_name", sa.Text(), nullable=True),
        sa.Column("language_code", sa.Text(), nullable=True),
        sa.Column(
            "is_premium",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "is_banned",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "banned_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column("banned_by_id", sa.BigInteger(), nullable=True),
        sa.Column("ban_reason", sa.Text(), nullable=True),
        sa.Column(
            "subscription_until",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "profile_views_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("referrer_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "registered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.ForeignKeyConstraint(
            ["banned_by_id"],
            ["users.id"],
            name="fk_users_banned_by_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["referrer_id"],
            ["users.id"],
            name="fk_users_referrer_id_users",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
    )
    op.create_index(
        "ix_users_username",
        "users",
        ["username"],
        unique=False,
    )
    op.create_index(
        "ix_users_referrer_id",
        "users",
        ["referrer_id"],
        unique=False,
    )
    op.create_index(
        "ix_users_is_banned_last_seen_at",
        "users",
        ["is_banned", "last_seen_at"],
        unique=False,
    )

    op.create_table(
        "wallets",
        sa.Column(
            "user_id",
            sa.BigInteger(),
            nullable=False,
            autoincrement=False,
        ),
        sa.Column(
            "balance_usdt",
            sa.Numeric(20, 8),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "frozen_usdt",
            sa.Numeric(20, 8),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "total_deposited_usdt",
            sa.Numeric(20, 8),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "total_withdrawn_usdt",
            sa.Numeric(20, 8),
            nullable=False,
            server_default=sa.text("0"),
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
            "balance_usdt >= 0",
            name="balance_usdt_non_negative",
        ),
        sa.CheckConstraint(
            "frozen_usdt >= 0",
            name="frozen_usdt_non_negative",
        ),
        sa.CheckConstraint(
            "total_deposited_usdt >= 0",
            name="total_deposited_usdt_non_negative",
        ),
        sa.CheckConstraint(
            "total_withdrawn_usdt >= 0",
            name="total_withdrawn_usdt_non_negative",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_wallets_user_id_users",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", name="pk_wallets"),
    )


def downgrade() -> None:
    """Drop ``wallets`` and ``users`` together with their indexes."""
    op.drop_table("wallets")
    op.drop_index("ix_users_is_banned_last_seen_at", table_name="users")
    op.drop_index("ix_users_referrer_id", table_name="users")
    op.drop_index("ix_users_username", table_name="users")
    op.drop_table("users")
