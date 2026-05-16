"""Unit tests for :class:`~src.core.services.deal_service.DealService`.

Fixture setup follows the same pattern as
``tests/unit/test_repositories_deal.py`` and
``tests/unit/test_user_service.py``: a fresh in-memory ``aiosqlite``
engine with a ``StaticPool``, schema materialised through
``Base.metadata.create_all``, and per-test disposal. The service is
exercised against real :class:`DealRepository` and
:class:`UserRepository` instances on a shared session.
"""

from __future__ import annotations

import re
import string
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import src.core.models  # noqa: F401  # registers all models in Base.metadata
from src.core.exceptions import (
    DealDraftIncompleteError,
    DealValidationError,
    DomainError,
)
from src.core.models import DealCreatorRole, DealStatus
from src.core.repositories.deal_repo import DealRepository
from src.core.repositories.user_repo import UserRepository
from src.core.services.deal_service import (
    DealDraftData,
    DealService,
    FinalizeDealResult,
)
from src.db.base import Base

_CREATOR_ID = 1001
"""Telegram user id reused across happy-path tests."""

_DEFAULT_TERMS = (
    "Buyer pays 100 USDT in advance, seller delivers the source code archive within 24 hours."
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    """Provide a fresh in-memory async engine per test."""
    eng = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        future=True,
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    try:
        yield eng
    finally:
        async with eng.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await eng.dispose()


@pytest_asyncio.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Session factory bound to the per-test engine."""
    return async_sessionmaker(bind=engine, expire_on_commit=False, class_=AsyncSession)


@pytest_asyncio.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A single session opened (and rolled back) per test."""
    async with session_factory() as s:
        try:
            yield s
        finally:
            await s.rollback()


@pytest_asyncio.fixture
async def user_repo(session: AsyncSession) -> UserRepository:
    return UserRepository(session)


@pytest_asyncio.fixture
async def deal_repo(session: AsyncSession) -> DealRepository:
    return DealRepository(session)


@pytest_asyncio.fixture
def service(deal_repo: DealRepository) -> DealService:
    """Service with the limits the production wizard uses."""
    return DealService(
        deal_repo,
        commission_pct=Decimal("3.00"),
        min_deal_amount_usdt=Decimal("1"),
        max_deal_amount_usdt=Decimal("100000"),
        deal_timeout_minutes=15,
    )


@pytest_asyncio.fixture
async def creator_user(user_repo: UserRepository) -> int:
    """Insert the creator so the FK ``deals.creator_id -> users.id`` holds."""
    await user_repo.create_user(user_id=_CREATOR_ID, username="creator")
    return _CREATOR_ID


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_full_draft(service: DealService, creator_id: int = _CREATOR_ID) -> DealDraftData:
    """Walk a draft through every wizard step and return the final state."""
    draft = service.start_creation(creator_id)
    draft = service.set_role(draft, DealCreatorRole.BUYER)
    draft = service.set_amount(draft, Decimal("100"))
    draft = service.set_commission_share(draft, 50)
    draft = service.set_terms(draft, _DEFAULT_TERMS)
    return draft


# ---------------------------------------------------------------------------
# start_creation
# ---------------------------------------------------------------------------


class TestStartCreation:
    def test_returns_draft_with_creator_id(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        assert isinstance(draft, DealDraftData)
        assert draft.creator_id == _CREATOR_ID
        assert draft.creator_role is None
        assert draft.amount_usdt is None
        assert draft.creator_commission_share is None
        assert draft.terms is None

    def test_rejects_zero_creator_id(self, service: DealService) -> None:
        with pytest.raises(DealValidationError):
            service.start_creation(0)

    def test_rejects_negative_creator_id(self, service: DealService) -> None:
        with pytest.raises(DealValidationError):
            service.start_creation(-1)

    def test_rejects_non_int_creator_id(self, service: DealService) -> None:
        with pytest.raises(DealValidationError):
            service.start_creation("1001")  # type: ignore[arg-type]

    def test_rejects_bool_creator_id(self, service: DealService) -> None:
        with pytest.raises(DealValidationError):
            service.start_creation(True)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# set_role
# ---------------------------------------------------------------------------


class TestSetRole:
    def test_stores_buyer_role(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_role(draft, DealCreatorRole.BUYER)

        assert updated.creator_role == DealCreatorRole.BUYER
        assert updated.creator_id == _CREATOR_ID

    def test_stores_seller_role(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_role(draft, DealCreatorRole.SELLER)

        assert updated.creator_role == DealCreatorRole.SELLER

    def test_does_not_mutate_input_draft(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        service.set_role(draft, DealCreatorRole.SELLER)

        assert draft.creator_role is None

    def test_rejects_string_role(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_role(draft, "buyer")  # type: ignore[arg-type]

    def test_rejects_none_role(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_role(draft, None)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# set_amount
# ---------------------------------------------------------------------------


class TestSetAmount:
    def test_accepts_decimal(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, Decimal("25.5"))

        assert isinstance(updated.amount_usdt, Decimal)
        assert updated.amount_usdt == Decimal("25.50000000")

    def test_accepts_string(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, "100.5")

        assert isinstance(updated.amount_usdt, Decimal)
        assert updated.amount_usdt == Decimal("100.50000000")

    def test_accepts_int(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, 100)

        assert isinstance(updated.amount_usdt, Decimal)
        assert updated.amount_usdt == Decimal("100.00000000")

    def test_normalises_to_eight_decimal_places(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, Decimal("1"))

        exponent = updated.amount_usdt.as_tuple().exponent  # type: ignore[union-attr]
        assert exponent == -8

    def test_rejects_float_input(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, 0.1)  # type: ignore[arg-type]

    def test_rejects_zero(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, Decimal("0"))

    def test_rejects_negative(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, Decimal("-1"))

    def test_rejects_below_minimum(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, Decimal("0.5"))

    def test_rejects_above_maximum(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, Decimal("100001"))

    def test_accepts_minimum_boundary(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, Decimal("1"))

        assert updated.amount_usdt == Decimal("1.00000000")

    def test_accepts_maximum_boundary(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, Decimal("100000"))

        assert updated.amount_usdt == Decimal("100000.00000000")

    def test_rejects_more_than_eight_decimal_places(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, Decimal("1.123456789"))

    def test_does_not_silently_round(self, service: DealService) -> None:
        """A 9-decimal-place input must raise instead of being rounded."""
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, "1.000000001")

    def test_accepts_exactly_eight_decimal_places(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_amount(draft, Decimal("1.12345678"))

        assert updated.amount_usdt == Decimal("1.12345678")

    def test_rejects_garbage_string(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, "not-a-number")

    def test_rejects_nan_string(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, "NaN")

    def test_rejects_bool_input(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_amount(draft, True)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# set_commission_share
# ---------------------------------------------------------------------------


class TestSetCommissionShare:
    @pytest.mark.parametrize("value", [0, 25, 50, 75, 100])
    def test_accepts_allowed_int_values(self, service: DealService, value: int) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_commission_share(draft, value)

        assert isinstance(updated.creator_commission_share, Decimal)
        assert updated.creator_commission_share == Decimal(value)

    @pytest.mark.parametrize("value", ["0", "25", "50", "75", "100"])
    def test_accepts_allowed_string_values(self, service: DealService, value: str) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_commission_share(draft, value)

        assert updated.creator_commission_share == Decimal(value)

    @pytest.mark.parametrize("value", [Decimal("0"), Decimal("50"), Decimal("100")])
    def test_accepts_allowed_decimal_values(self, service: DealService, value: Decimal) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_commission_share(draft, value)

        assert updated.creator_commission_share == value

    def test_stores_two_decimal_places(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_commission_share(draft, 50)

        exponent = updated.creator_commission_share.as_tuple().exponent  # type: ignore[union-attr]
        assert exponent == -2

    @pytest.mark.parametrize("value", [10, 33, 101, -1, 200])
    def test_rejects_disallowed_int_values(self, service: DealService, value: int) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_commission_share(draft, value)

    def test_rejects_float_input(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_commission_share(draft, 50.0)  # type: ignore[arg-type]

    def test_rejects_garbage_string(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_commission_share(draft, "fifty")


# ---------------------------------------------------------------------------
# set_terms
# ---------------------------------------------------------------------------


class TestSetTerms:
    def test_stores_valid_terms(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_terms(draft, _DEFAULT_TERMS)

        assert updated.terms == _DEFAULT_TERMS

    def test_strips_surrounding_whitespace(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        updated = service.set_terms(draft, f"   {_DEFAULT_TERMS}   \n")

        assert updated.terms == _DEFAULT_TERMS

    def test_rejects_too_short_terms(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_terms(draft, "Too short.")

    def test_rejects_whitespace_only_terms(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_terms(draft, "    \n  \t  ")

    def test_rejects_empty_string(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_terms(draft, "")

    def test_strips_then_checks_minimum(self, service: DealService) -> None:
        """A 29-char body padded with whitespace is still rejected."""
        draft = service.start_creation(_CREATOR_ID)
        twenty_nine = "x" * 29
        with pytest.raises(DealValidationError):
            service.set_terms(draft, f"   {twenty_nine}   ")

    def test_accepts_exactly_minimum_length(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)
        thirty = "x" * 30

        updated = service.set_terms(draft, thirty)

        assert updated.terms == thirty

    def test_rejects_too_long_terms(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)
        too_long = "x" * 4001

        with pytest.raises(DealValidationError):
            service.set_terms(draft, too_long)

    def test_accepts_exactly_maximum_length(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)
        max_len = "x" * 4000

        updated = service.set_terms(draft, max_len)

        assert updated.terms == max_len

    def test_rejects_non_string(self, service: DealService) -> None:
        draft = service.start_creation(_CREATOR_ID)

        with pytest.raises(DealValidationError):
            service.set_terms(draft, 12345)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# finalize_creation
# ---------------------------------------------------------------------------


class TestFinalizeIncompleteDraft:
    async def test_missing_role_raises(self, service: DealService, creator_user: int) -> None:
        draft = DealDraftData(
            creator_id=creator_user,
            creator_role=None,
            amount_usdt=Decimal("100.00000000"),
            creator_commission_share=Decimal("50.00"),
            terms=_DEFAULT_TERMS,
        )

        with pytest.raises(DealDraftIncompleteError):
            await service.finalize_creation(draft)

    async def test_missing_amount_raises(self, service: DealService, creator_user: int) -> None:
        draft = DealDraftData(
            creator_id=creator_user,
            creator_role=DealCreatorRole.BUYER,
            amount_usdt=None,
            creator_commission_share=Decimal("50.00"),
            terms=_DEFAULT_TERMS,
        )

        with pytest.raises(DealDraftIncompleteError):
            await service.finalize_creation(draft)

    async def test_missing_commission_share_raises(
        self, service: DealService, creator_user: int
    ) -> None:
        draft = DealDraftData(
            creator_id=creator_user,
            creator_role=DealCreatorRole.BUYER,
            amount_usdt=Decimal("100.00000000"),
            creator_commission_share=None,
            terms=_DEFAULT_TERMS,
        )

        with pytest.raises(DealDraftIncompleteError):
            await service.finalize_creation(draft)

    async def test_missing_terms_raises(self, service: DealService, creator_user: int) -> None:
        draft = DealDraftData(
            creator_id=creator_user,
            creator_role=DealCreatorRole.BUYER,
            amount_usdt=Decimal("100.00000000"),
            creator_commission_share=Decimal("50.00"),
            terms=None,
        )

        with pytest.raises(DealDraftIncompleteError):
            await service.finalize_creation(draft)

    async def test_incomplete_error_is_validation_error(
        self, service: DealService, creator_user: int
    ) -> None:
        """Callers handling :class:`DealValidationError` keep working."""
        draft = DealDraftData(creator_id=creator_user)

        with pytest.raises(DealValidationError):
            await service.finalize_creation(draft)

    async def test_incomplete_error_is_domain_error(
        self, service: DealService, creator_user: int
    ) -> None:
        draft = DealDraftData(creator_id=creator_user)

        with pytest.raises(DomainError):
            await service.finalize_creation(draft)


class TestFinalizeHappyPath:
    async def test_creates_deal_in_pending_partner_status(
        self, service: DealService, creator_user: int
    ) -> None:
        draft = _make_full_draft(service, creator_user)

        result = await service.finalize_creation(draft)

        assert isinstance(result, FinalizeDealResult)
        assert result.deal.status == DealStatus.PENDING_PARTNER

    async def test_persists_input_fields(self, service: DealService, creator_user: int) -> None:
        draft = service.start_creation(creator_user)
        draft = service.set_role(draft, DealCreatorRole.SELLER)
        draft = service.set_amount(draft, Decimal("250"))
        draft = service.set_commission_share(draft, 25)
        draft = service.set_terms(draft, _DEFAULT_TERMS)

        result = await service.finalize_creation(draft)

        assert result.deal.creator_id == creator_user
        assert result.deal.creator_role == DealCreatorRole.SELLER
        assert result.deal.amount_usdt == Decimal("250.00000000")
        assert result.deal.creator_commission_share == Decimal("25.00")
        assert result.deal.terms == _DEFAULT_TERMS
        assert result.deal.commission_pct == Decimal("3.00")

    async def test_partner_id_initially_none(self, service: DealService, creator_user: int) -> None:
        draft = _make_full_draft(service, creator_user)

        result = await service.finalize_creation(draft)

        assert result.deal.partner_id is None

    async def test_expires_at_is_set_in_the_future(
        self, service: DealService, creator_user: int
    ) -> None:
        before = datetime.now(UTC)
        draft = _make_full_draft(service, creator_user)

        result = await service.finalize_creation(draft)

        after = datetime.now(UTC)
        assert result.deal.expires_at is not None

        # SQLite's DateTime column returns naive datetimes even when
        # declared with ``timezone=True`` - PostgreSQL would return a
        # tz-aware value. Normalise to UTC to make the assertion
        # cross-dialect.
        expires_at = result.deal.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)

        # Roughly now + 15 minutes; allow a generous window.
        delta_min = expires_at - before
        delta_max = expires_at - after
        assert timedelta(minutes=14, seconds=30) <= delta_min <= timedelta(minutes=15, seconds=30)
        assert timedelta(minutes=14) <= delta_max <= timedelta(minutes=16)

    async def test_deeplink_token_is_url_safe(
        self, service: DealService, creator_user: int
    ) -> None:
        draft = _make_full_draft(service, creator_user)

        result = await service.finalize_creation(draft)

        token = result.deeplink_token
        assert token
        assert token == result.deal.deeplink_token
        # secrets.token_urlsafe uses base64-url alphabet (no padding).
        url_safe_chars = set(string.ascii_letters + string.digits + "-_")
        assert all(ch in url_safe_chars for ch in token)
        assert re.fullmatch(r"[A-Za-z0-9_-]+", token) is not None
        # 32 random bytes encode to ~43 chars; we only assert a lower
        # bound so the test does not depend on base64url padding
        # behaviour across Python versions.
        assert len(token) >= 40

    async def test_deeplink_tokens_are_unique_across_calls(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        first = await service.finalize_creation(_make_full_draft(service, creator_user))
        second = await service.finalize_creation(_make_full_draft(service, creator_user))

        assert first.deeplink_token != second.deeplink_token

    async def test_deeplink_token_does_not_contain_creator_id(
        self,
        service: DealService,
        user_repo: UserRepository,
    ) -> None:
        await user_repo.create_user(user_id=12345678, username="bob")
        draft = _make_full_draft(service, 12345678)

        result = await service.finalize_creation(draft)

        assert "12345678" not in result.deeplink_token

    async def test_creates_deal_event_with_payload(
        self, service: DealService, creator_user: int
    ) -> None:
        draft = service.start_creation(creator_user)
        draft = service.set_role(draft, DealCreatorRole.BUYER)
        draft = service.set_amount(draft, Decimal("75.5"))
        draft = service.set_commission_share(draft, 75)
        draft = service.set_terms(draft, _DEFAULT_TERMS)

        result = await service.finalize_creation(draft)

        assert result.event.event_type == "created"
        assert result.event.deal_id == result.deal.id
        assert result.event.actor_id == creator_user
        assert result.event.payload is not None
        assert "amount_usdt" in result.event.payload
        assert "creator_role" in result.event.payload
        assert "creator_commission_share" in result.event.payload
        assert result.event.payload["creator_role"] == "buyer"
        # Money values travel as strings to keep JSONB / SQLite JSON happy.
        assert Decimal(result.event.payload["amount_usdt"]) == Decimal("75.50000000")
        assert Decimal(result.event.payload["creator_commission_share"]) == Decimal("75.00")

    async def test_event_is_persisted_alongside_deal(
        self,
        service: DealService,
        creator_user: int,
        deal_repo: DealRepository,
    ) -> None:
        draft = _make_full_draft(service, creator_user)

        result = await service.finalize_creation(draft)

        events = await deal_repo.list_events(result.deal.id)
        assert len(events) == 1
        assert events[0].id == result.event.id


# ---------------------------------------------------------------------------
# No implicit commit: rollback rolls back deal AND event together.
# ---------------------------------------------------------------------------


class TestNoImplicitCommit:
    async def test_finalize_is_rolled_back_without_commit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        # Stage 1: pre-create the user in its own committed transaction so
        # the FK on ``deals.creator_id`` is satisfied. The service-level
        # rollback that follows must not undo this user.
        async with session_factory() as s:
            await UserRepository(s).create_user(user_id=42, username="ghost")
            await s.commit()

        deal_id: uuid.UUID
        event_id: int
        # Stage 2: open a session, finalize a deal, verify the rows are
        # visible inside the session, then roll back.
        async with session_factory() as s:
            deal_repo = DealRepository(s)
            user_repo = UserRepository(s)
            service = DealService(
                deal_repo,
                commission_pct=Decimal("3.00"),
                min_deal_amount_usdt=Decimal("1"),
                max_deal_amount_usdt=Decimal("100000"),
                deal_timeout_minutes=15,
            )
            draft = _make_full_draft(service, creator_id=42)
            result = await service.finalize_creation(draft)
            deal_id = result.deal.id
            event_id = result.event.id

            assert (await deal_repo.get_by_id(deal_id)) is not None
            assert await deal_repo.list_events(deal_id)
            # Sanity: user we depend on is still the one we created.
            assert (await user_repo.get_by_id(42)) is not None

            await s.rollback()

        # Stage 3: from a fresh session, neither the deal nor its event
        # must exist - the service did not commit.
        async with session_factory() as s2:
            deal_repo2 = DealRepository(s2)
            user_repo2 = UserRepository(s2)

            assert await deal_repo2.get_by_id(deal_id) is None
            assert await deal_repo2.list_events(deal_id) == []
            # And: the user pre-created in stage 1 is unaffected.
            assert await user_repo2.get_by_id(42) is not None
            assert event_id is not None  # value was assigned, just to silence linter
