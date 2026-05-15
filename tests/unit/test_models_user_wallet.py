"""Unit tests for ``User`` and ``Wallet`` ORM models.

These tests only inspect SQLAlchemy metadata: table shape, primary keys,
foreign keys, indexes and check constraints. No database connection is
needed, which keeps the tests fast and runnable in any environment.
"""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    Text,
)
from sqlalchemy.types import BigInteger as BigIntegerType

import src.core.models  # noqa: F401  # ensure models are registered
from src.core.models import User, Wallet
from src.db.base import Base


class TestModelsRegistration:
    def test_importing_package_registers_both_tables(self) -> None:
        assert "users" in Base.metadata.tables
        assert "wallets" in Base.metadata.tables

    def test_user_model_uses_users_table(self) -> None:
        assert User.__tablename__ == "users"
        assert User.__table__ is Base.metadata.tables["users"]

    def test_wallet_model_uses_wallets_table(self) -> None:
        assert Wallet.__tablename__ == "wallets"
        assert Wallet.__table__ is Base.metadata.tables["wallets"]


class TestUserTable:
    def test_user_table_has_expected_columns(self) -> None:
        expected = {
            "id",
            "username",
            "first_name",
            "last_name",
            "language_code",
            "is_premium",
            "is_banned",
            "banned_at",
            "banned_by_id",
            "ban_reason",
            "subscription_until",
            "profile_views_count",
            "referrer_id",
            "registered_at",
            "last_seen_at",
        }
        actual = {col.name for col in User.__table__.columns}
        assert expected <= actual, f"Missing columns: {expected - actual}"

    def test_user_id_is_primary_key(self) -> None:
        pk_cols = {col.name for col in User.__table__.primary_key.columns}
        assert pk_cols == {"id"}

    def test_user_id_is_bigint_and_not_autoincrement(self) -> None:
        col = User.__table__.c.id
        assert isinstance(col.type, BigIntegerType)
        assert col.autoincrement is False
        assert col.nullable is False

    def test_user_boolean_columns_are_not_null(self) -> None:
        for name in ("is_premium", "is_banned"):
            col = User.__table__.c[name]
            assert isinstance(col.type, Boolean), f"{name} must be Boolean"
            assert col.nullable is False, f"{name} must be NOT NULL"
            assert col.server_default is not None, f"{name} must have a server_default"

    def test_user_text_nullable_columns(self) -> None:
        for name in (
            "username",
            "first_name",
            "last_name",
            "language_code",
            "ban_reason",
        ):
            col = User.__table__.c[name]
            assert isinstance(col.type, Text), f"{name} must be Text"
            assert col.nullable is True, f"{name} must be nullable"

    def test_user_timestamp_columns_are_timezone_aware(self) -> None:
        for name in (
            "banned_at",
            "subscription_until",
            "registered_at",
            "last_seen_at",
        ):
            col = User.__table__.c[name]
            assert isinstance(col.type, DateTime), f"{name} must be DateTime"
            assert col.type.timezone is True, f"{name} must be tz-aware"

    def test_user_profile_views_count_is_integer_not_null(self) -> None:
        col = User.__table__.c.profile_views_count
        assert isinstance(col.type, Integer)
        assert col.nullable is False
        assert col.server_default is not None

    def test_user_registered_at_and_last_seen_at_are_not_null(self) -> None:
        for name in ("registered_at", "last_seen_at"):
            col = User.__table__.c[name]
            assert col.nullable is False
            assert col.server_default is not None

    def test_user_self_reference_fks_set_null_on_delete(self) -> None:
        fks_by_col: dict[str, list[ForeignKeyConstraint]] = {}
        for fk in User.__table__.foreign_key_constraints:
            for col_name in [c.name for c in fk.columns]:
                fks_by_col.setdefault(col_name, []).append(fk)

        for col_name in ("banned_by_id", "referrer_id"):
            assert col_name in fks_by_col, f"No FK on users.{col_name}"
            fk = fks_by_col[col_name][0]
            assert fk.ondelete == "SET NULL"
            referenced = {el.target_fullname for el in fk.elements}
            assert referenced == {"users.id"}

    def test_user_indexes_present(self) -> None:
        names = {idx.name for idx in User.__table__.indexes}
        assert "ix_users_username" in names
        assert "ix_users_referrer_id" in names
        assert "ix_users_is_banned_last_seen_at" in names

    def test_user_composite_index_columns(self) -> None:
        idx = next(i for i in User.__table__.indexes if i.name == "ix_users_is_banned_last_seen_at")
        assert isinstance(idx, Index)
        cols = [c.name for c in idx.columns]
        assert cols == ["is_banned", "last_seen_at"]


class TestWalletTable:
    MONEY_COLUMNS = (
        "balance_usdt",
        "frozen_usdt",
        "total_deposited_usdt",
        "total_withdrawn_usdt",
    )

    def test_wallet_table_has_expected_columns(self) -> None:
        expected = {
            "user_id",
            "balance_usdt",
            "frozen_usdt",
            "total_deposited_usdt",
            "total_withdrawn_usdt",
            "created_at",
            "updated_at",
        }
        actual = {col.name for col in Wallet.__table__.columns}
        assert expected == actual

    def test_wallet_user_id_is_primary_key(self) -> None:
        pk_cols = {col.name for col in Wallet.__table__.primary_key.columns}
        assert pk_cols == {"user_id"}

    def test_wallet_user_id_is_bigint(self) -> None:
        col = Wallet.__table__.c.user_id
        assert isinstance(col.type, BigIntegerType)
        assert col.autoincrement is False
        assert col.nullable is False

    def test_wallet_money_columns_use_numeric_20_8(self) -> None:
        for name in self.MONEY_COLUMNS:
            col = Wallet.__table__.c[name]
            assert isinstance(col.type, Numeric), (
                f"{name} must be NUMERIC, not {type(col.type).__name__}"
            )
            assert not isinstance(col.type, Float), (
                f"{name} must never be Float — money lives in Decimal"
            )
            assert col.type.precision == 20, (
                f"{name} precision must be 20, got {col.type.precision}"
            )
            assert col.type.scale == 8, f"{name} scale must be 8, got {col.type.scale}"

    def test_wallet_money_columns_not_null_with_default_zero(self) -> None:
        for name in self.MONEY_COLUMNS:
            col = Wallet.__table__.c[name]
            assert col.nullable is False, f"{name} must be NOT NULL"
            assert col.server_default is not None, f"{name} must have server_default=0"

    def test_wallet_timestamp_columns_are_timezone_aware(self) -> None:
        for name in ("created_at", "updated_at"):
            col = Wallet.__table__.c[name]
            assert isinstance(col.type, DateTime)
            assert col.type.timezone is True
            assert col.nullable is False
            assert col.server_default is not None

    def test_wallet_updated_at_has_onupdate(self) -> None:
        col = Wallet.__table__.c.updated_at
        assert col.onupdate is not None, "updated_at must auto-refresh via onupdate=func.now()"

    def test_wallet_fk_user_id_to_users_id_cascade_delete(self) -> None:
        fks = list(Wallet.__table__.foreign_key_constraints)
        assert len(fks) == 1
        fk = fks[0]
        assert [c.name for c in fk.columns] == ["user_id"]
        assert {el.target_fullname for el in fk.elements} == {"users.id"}
        assert fk.ondelete == "CASCADE"

    def test_wallet_has_non_negative_check_constraints(self) -> None:
        check_columns: set[str] = set()
        for c in Wallet.__table__.constraints:
            if not isinstance(c, CheckConstraint):
                continue
            sql = str(c.sqltext).lower()
            for name in self.MONEY_COLUMNS:
                if name in sql and ">=" in sql and "0" in sql:
                    check_columns.add(name)

        assert set(self.MONEY_COLUMNS) <= check_columns, (
            "Every money column must have a >= 0 CHECK constraint; "
            f"missing: {set(self.MONEY_COLUMNS) - check_columns}"
        )
