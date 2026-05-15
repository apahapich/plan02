"""Unit tests for ``Deal`` and ``DealEvent`` ORM models.

Like the ``users`` / ``wallets`` tests, these only inspect SQLAlchemy
metadata: table shape, primary keys, foreign keys, indexes, enums and
check constraints. No database connection is required, which keeps
the suite fast and runnable in any environment.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKeyConstraint,
    Numeric,
    Text,
    UniqueConstraint,
)
from sqlalchemy.types import BigInteger as BigIntegerType
from sqlalchemy.types import Uuid as UuidType

import src.core.models  # noqa: F401  # ensure all models are registered
from src.core.models import Deal, DealCreatorRole, DealEvent, DealStatus
from src.db.base import Base


class TestModelsRegistration:
    """``import src.core.models`` must register every table."""

    def test_importing_package_registers_deal_tables(self) -> None:
        assert "deals" in Base.metadata.tables
        assert "deal_events" in Base.metadata.tables

    def test_importing_package_keeps_existing_tables(self) -> None:
        assert "users" in Base.metadata.tables
        assert "wallets" in Base.metadata.tables

    def test_deal_model_uses_deals_table(self) -> None:
        assert Deal.__tablename__ == "deals"
        assert Deal.__table__ is Base.metadata.tables["deals"]

    def test_deal_event_model_uses_deal_events_table(self) -> None:
        assert DealEvent.__tablename__ == "deal_events"
        assert DealEvent.__table__ is Base.metadata.tables["deal_events"]


class TestDealsTable:
    """Column shape, types, defaults and constraints of ``deals``."""

    EXPECTED_COLUMNS = {
        "id",
        "creator_id",
        "partner_id",
        "creator_role",
        "amount_usdt",
        "commission_pct",
        "creator_commission_share",
        "terms",
        "status",
        "deeplink_token",
        "expires_at",
        "accepted_at",
        "completed_at",
        "cancelled_at",
        "cancellation_reason",
        "is_deleted",
        "deleted_at",
        "deleted_by_id",
        "created_at",
        "updated_at",
    }

    def test_deals_has_expected_columns(self) -> None:
        actual = {c.name for c in Deal.__table__.columns}
        missing = self.EXPECTED_COLUMNS - actual
        assert not missing, f"Missing columns on deals: {missing}"

    def test_deals_id_is_uuid_pk(self) -> None:
        col = Deal.__table__.c.id
        assert isinstance(col.type, UuidType), (
            f"deals.id must be UUID-compatible, got {type(col.type).__name__}"
        )
        assert col.nullable is False
        pk_cols = {c.name for c in Deal.__table__.primary_key.columns}
        assert pk_cols == {"id"}

    def test_deals_id_default_is_uuid4(self) -> None:
        col = Deal.__table__.c.id
        assert col.default is not None, (
            "deals.id must have a Python-side default (uuid.uuid4)"
        )

    def test_deals_creator_id_is_bigint_not_null(self) -> None:
        col = Deal.__table__.c.creator_id
        assert isinstance(col.type, BigIntegerType)
        assert col.nullable is False

    def test_deals_partner_id_is_bigint_nullable(self) -> None:
        col = Deal.__table__.c.partner_id
        assert isinstance(col.type, BigIntegerType)
        assert col.nullable is True

    def test_deals_amount_usdt_is_numeric_20_8_not_float(self) -> None:
        col = Deal.__table__.c.amount_usdt
        assert isinstance(col.type, Numeric), (
            f"amount_usdt must be NUMERIC, got {type(col.type).__name__}"
        )
        assert not isinstance(col.type, Float), (
            "amount_usdt must never be Float - money lives in Decimal"
        )
        assert col.type.precision == 20
        assert col.type.scale == 8
        assert col.nullable is False

    def test_deals_commission_pct_is_numeric_5_2_with_default(self) -> None:
        col = Deal.__table__.c.commission_pct
        assert isinstance(col.type, Numeric)
        assert col.type.precision == 5
        assert col.type.scale == 2
        assert col.nullable is False
        assert col.server_default is not None

    def test_deals_creator_commission_share_is_numeric_5_2(self) -> None:
        col = Deal.__table__.c.creator_commission_share
        assert isinstance(col.type, Numeric)
        assert col.type.precision == 5
        assert col.type.scale == 2
        assert col.nullable is False

    def test_deals_terms_is_text_not_null(self) -> None:
        col = Deal.__table__.c.terms
        assert isinstance(col.type, Text)
        assert col.nullable is False

    def test_deals_status_is_sa_enum_not_null_with_default(self) -> None:
        col = Deal.__table__.c.status
        assert isinstance(col.type, sa.Enum)
        assert col.nullable is False
        assert col.server_default is not None

    def test_deals_creator_role_is_sa_enum_not_null(self) -> None:
        col = Deal.__table__.c.creator_role
        assert isinstance(col.type, sa.Enum)
        assert col.nullable is False

    def test_deals_deeplink_token_is_text_not_null_unique(self) -> None:
        col = Deal.__table__.c.deeplink_token
        assert isinstance(col.type, Text)
        assert col.nullable is False

        unique_cols: set[str] = set()
        for c in Deal.__table__.constraints:
            if isinstance(c, UniqueConstraint):
                unique_cols.update(uc.name for uc in c.columns)
        assert "deeplink_token" in unique_cols or col.unique is True, (
            "deeplink_token must have a UNIQUE constraint"
        )

    def test_deals_timestamp_columns_are_timezone_aware(self) -> None:
        for name in (
            "expires_at",
            "accepted_at",
            "completed_at",
            "cancelled_at",
            "deleted_at",
            "created_at",
            "updated_at",
        ):
            col = Deal.__table__.c[name]
            assert isinstance(col.type, DateTime), f"{name} must be DateTime"
            assert col.type.timezone is True, f"{name} must be tz-aware"

    def test_deals_expires_at_not_null(self) -> None:
        assert Deal.__table__.c.expires_at.nullable is False

    def test_deals_optional_timestamps_are_nullable(self) -> None:
        for name in ("accepted_at", "completed_at", "cancelled_at", "deleted_at"):
            assert Deal.__table__.c[name].nullable is True, (
                f"{name} must be nullable"
            )

    def test_deals_cancellation_reason_text_nullable(self) -> None:
        col = Deal.__table__.c.cancellation_reason
        assert isinstance(col.type, Text)
        assert col.nullable is True

    def test_deals_is_deleted_boolean_not_null_with_default(self) -> None:
        col = Deal.__table__.c.is_deleted
        assert isinstance(col.type, Boolean)
        assert col.nullable is False
        assert col.server_default is not None

    def test_deals_created_at_and_updated_at_have_server_default(self) -> None:
        for name in ("created_at", "updated_at"):
            col = Deal.__table__.c[name]
            assert col.nullable is False
            assert col.server_default is not None

    def test_deals_updated_at_has_onupdate(self) -> None:
        col = Deal.__table__.c.updated_at
        assert col.onupdate is not None, (
            "updated_at must auto-refresh via onupdate=func.now()"
        )

    def test_deals_creator_id_fk_to_users_id(self) -> None:
        fks = _fks_on_column(Deal, "creator_id")
        assert len(fks) == 1
        assert {el.target_fullname for el in fks[0].elements} == {"users.id"}

    def test_deals_partner_id_fk_to_users_id(self) -> None:
        fks = _fks_on_column(Deal, "partner_id")
        assert len(fks) == 1
        assert {el.target_fullname for el in fks[0].elements} == {"users.id"}

    def test_deals_deleted_by_id_fk_to_users_id_set_null(self) -> None:
        fks = _fks_on_column(Deal, "deleted_by_id")
        assert len(fks) == 1
        assert {el.target_fullname for el in fks[0].elements} == {"users.id"}
        assert fks[0].ondelete == "SET NULL"

    def test_deals_indexes_present(self) -> None:
        names = {idx.name for idx in Deal.__table__.indexes}
        for required in (
            "ix_deals_creator_id_status",
            "ix_deals_partner_id_status",
            "ix_deals_status_expires_at",
            "ix_deals_created_at",
        ):
            assert required in names, f"Index {required} is missing"

    def test_deals_composite_indexes_have_expected_columns(self) -> None:
        index_columns = {
            idx.name: [c.name for c in idx.columns]
            for idx in Deal.__table__.indexes
        }
        assert index_columns["ix_deals_creator_id_status"] == ["creator_id", "status"]
        assert index_columns["ix_deals_partner_id_status"] == ["partner_id", "status"]
        assert index_columns["ix_deals_status_expires_at"] == ["status", "expires_at"]

    def test_deals_amount_usdt_positive_check(self) -> None:
        found = False
        for c in Deal.__table__.constraints:
            if not isinstance(c, CheckConstraint):
                continue
            sql = str(c.sqltext).lower()
            if "amount_usdt" in sql and ">" in sql and "0" in sql:
                found = True
                break
        assert found, (
            "deals must have a CHECK constraint amount_usdt > 0"
        )


class TestDealEventsTable:
    """Column shape, types, defaults and constraints of ``deal_events``."""

    EXPECTED_COLUMNS = {
        "id",
        "deal_id",
        "actor_id",
        "event_type",
        "payload",
        "created_at",
    }

    def test_deal_events_has_expected_columns(self) -> None:
        actual = {c.name for c in DealEvent.__table__.columns}
        assert actual == self.EXPECTED_COLUMNS

    def test_deal_events_id_is_bigint_pk(self) -> None:
        col = DealEvent.__table__.c.id
        assert isinstance(col.type, BigIntegerType)
        pk_cols = {c.name for c in DealEvent.__table__.primary_key.columns}
        assert pk_cols == {"id"}

    def test_deal_events_deal_id_is_uuid_not_null(self) -> None:
        col = DealEvent.__table__.c.deal_id
        assert isinstance(col.type, UuidType)
        assert col.nullable is False

    def test_deal_events_deal_id_fk_to_deals_id(self) -> None:
        fks = _fks_on_column(DealEvent, "deal_id")
        assert len(fks) == 1
        assert {el.target_fullname for el in fks[0].elements} == {"deals.id"}

    def test_deal_events_actor_id_fk_to_users_id(self) -> None:
        col = DealEvent.__table__.c.actor_id
        assert isinstance(col.type, BigIntegerType)
        assert col.nullable is True
        fks = _fks_on_column(DealEvent, "actor_id")
        assert len(fks) == 1
        assert {el.target_fullname for el in fks[0].elements} == {"users.id"}

    def test_deal_events_event_type_is_text_not_null(self) -> None:
        col = DealEvent.__table__.c.event_type
        assert isinstance(col.type, Text)
        assert col.nullable is False

    def test_deal_events_payload_is_nullable(self) -> None:
        col = DealEvent.__table__.c.payload
        assert col.nullable is True

    def test_deal_events_created_at_tz_aware_with_default(self) -> None:
        col = DealEvent.__table__.c.created_at
        assert isinstance(col.type, DateTime)
        assert col.type.timezone is True
        assert col.nullable is False
        assert col.server_default is not None

    def test_deal_events_index_on_deal_id_created_at(self) -> None:
        names = {idx.name for idx in DealEvent.__table__.indexes}
        assert "ix_deal_events_deal_id_created_at" in names
        idx = next(
            i for i in DealEvent.__table__.indexes
            if i.name == "ix_deal_events_deal_id_created_at"
        )
        assert [c.name for c in idx.columns] == ["deal_id", "created_at"]


class TestDealStatusEnum:
    """``DealStatus`` is the source of truth for deal lifecycle values."""

    def test_deal_status_contains_all_required_values(self) -> None:
        actual = {member.value for member in DealStatus}
        expected = {
            "draft",
            "pending_partner",
            "accepted",
            "in_progress",
            "completed",
            "disputed",
            "cancelled",
            "expired",
        }
        assert actual == expected

    def test_deal_status_values_are_lowercase_strings(self) -> None:
        for member in DealStatus:
            assert isinstance(member.value, str)
            assert member.value == member.value.lower()


class TestDealCreatorRoleEnum:
    """``DealCreatorRole`` covers buyer / seller only."""

    def test_deal_creator_role_has_buyer_and_seller(self) -> None:
        actual = {member.value for member in DealCreatorRole}
        assert actual == {"buyer", "seller"}

    def test_deal_creator_role_values_are_lowercase_strings(self) -> None:
        for member in DealCreatorRole:
            assert isinstance(member.value, str)
            assert member.value == member.value.lower()


def _fks_on_column(model: type, column_name: str) -> list[ForeignKeyConstraint]:
    """Return all ``ForeignKeyConstraint`` objects covering ``column_name``."""
    return [
        fk
        for fk in model.__table__.foreign_key_constraints
        if any(c.name == column_name for c in fk.columns)
    ]
