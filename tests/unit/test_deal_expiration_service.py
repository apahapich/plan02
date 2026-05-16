"""Unit tests for :meth:`DealService.expire_pending_deals`.

The fixture setup mirrors ``tests/unit/test_deal_acceptance_service.py``
and ``tests/unit/test_deal_service.py``: a fresh in-memory ``aiosqlite``
engine with a ``StaticPool``, schema materialised through
``Base.metadata.create_all``, and per-test disposal. The service is
exercised against real :class:`DealRepository` and
:class:`UserRepository` instances on a shared session, with deals
seeded directly through the repository so we can pin ``expires_at``
to arbitrary points in time without going through the wizard.
"""

from __future__ import annotations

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
from src.core.models import Deal, DealCreatorRole, DealStatus
from src.core.repositories.deal_repo import DealRepository
from src.core.repositories.user_repo import UserRepository
from src.core.services.deal_service import (
    DealService,
    ExpirePendingDealsResult,
)
from src.db.base import Base

_CREATOR_ID = 1001
"""Telegram user id of the seeded deal creator."""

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
    """Seed the creator so the FK ``deals.creator_id -> users.id`` holds."""
    await user_repo.create_user(user_id=_CREATOR_ID, username="creator")
    return _CREATOR_ID


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _token() -> str:
    """Return a fresh, unique deeplink token for tests."""
    return f"tok-{uuid.uuid4().hex}"


async def _seed_deal(
    deal_repo: DealRepository,
    *,
    creator_id: int,
    expires_at: datetime,
    status: DealStatus = DealStatus.PENDING_PARTNER,
) -> Deal:
    """Insert a deal directly through the repository.

    Bypasses the wizard so we can pin ``expires_at`` to an arbitrary
    point in time without monkey-patching :func:`datetime.now`.
    """
    return await deal_repo.create_deal(
        creator_id=creator_id,
        creator_role=DealCreatorRole.BUYER,
        amount_usdt=Decimal("10.00"),
        commission_pct=Decimal("3.00"),
        creator_commission_share=Decimal("50.00"),
        terms=_DEFAULT_TERMS,
        deeplink_token=_token(),
        expires_at=expires_at,
        status=status,
    )


# ---------------------------------------------------------------------------
# Empty / no-op behaviour
# ---------------------------------------------------------------------------


class TestExpirePendingDealsEmpty:
    async def test_returns_zero_count_when_no_candidates(
        self,
        service: DealService,
    ) -> None:
        result = await service.expire_pending_deals(now=datetime.now(UTC))

        assert isinstance(result, ExpirePendingDealsResult)
        assert result.expired_count == 0
        assert result.deal_ids == []

    async def test_returns_zero_count_when_only_future_pending(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        await _seed_deal(deal_repo, creator_id=creator_user, expires_at=now + timedelta(minutes=10))

        result = await service.expire_pending_deals(now=now)

        assert result.expired_count == 0
        assert result.deal_ids == []


# ---------------------------------------------------------------------------
# Happy path: a single past pending deal
# ---------------------------------------------------------------------------


class TestExpirePendingDealsHappyPath:
    async def test_expires_one_past_pending_deal(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now - timedelta(minutes=1),
        )

        result = await service.expire_pending_deals(now=now)

        assert result.expired_count == 1
        assert result.deal_ids == [deal.id]

    async def test_status_is_expired_after_call(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now - timedelta(minutes=1),
        )

        await service.expire_pending_deals(now=now)

        fresh = await deal_repo.get_by_id(deal.id)
        assert fresh is not None
        assert fresh.status == DealStatus.EXPIRED

    async def test_cancellation_reason_is_set(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now - timedelta(minutes=1),
        )

        await service.expire_pending_deals(now=now)

        fresh = await deal_repo.get_by_id(deal.id)
        assert fresh is not None
        assert fresh.cancellation_reason == "expired_waiting_partner"
        assert fresh.cancelled_at is not None

    async def test_creates_expired_event_with_payload(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now - timedelta(minutes=1),
        )

        await service.expire_pending_deals(now=now)

        events = await deal_repo.list_events(deal.id)
        expired_events = [e for e in events if e.event_type == "expired"]
        assert len(expired_events) == 1
        event = expired_events[0]
        assert event.actor_id is None
        assert event.payload == {
            "old_status": "pending_partner",
            "new_status": "expired",
            "reason": "partner_timeout",
        }


# ---------------------------------------------------------------------------
# Boundary checks: who is and isn't expired
# ---------------------------------------------------------------------------


class TestExpirePendingDealsBoundaries:
    async def test_does_not_expire_future_pending_deal(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now + timedelta(minutes=10),
        )

        result = await service.expire_pending_deals(now=now)

        assert result.expired_count == 0
        assert deal.id not in result.deal_ids

        fresh = await deal_repo.get_by_id(deal.id)
        assert fresh is not None
        assert fresh.status == DealStatus.PENDING_PARTNER

    @pytest.mark.parametrize(
        "status",
        [
            DealStatus.ACCEPTED,
            DealStatus.IN_PROGRESS,
            DealStatus.COMPLETED,
            DealStatus.CANCELLED,
            DealStatus.DISPUTED,
            DealStatus.EXPIRED,
            DealStatus.DRAFT,
        ],
    )
    async def test_does_not_expire_non_pending_statuses(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
        status: DealStatus,
    ) -> None:
        """Non-pending statuses must be left untouched even with past expires_at.

        The repository query already filters them out, but we pin the
        contract at the service level too: the caller (the scheduler)
        must be able to rely on "this method only ever moves
        pending_partner -> expired".
        """
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now - timedelta(minutes=5),
            status=status,
        )

        result = await service.expire_pending_deals(now=now)

        assert deal.id not in result.deal_ids

        fresh = await deal_repo.get_by_id(deal.id)
        assert fresh is not None
        assert fresh.status == status

    async def test_does_not_expire_soft_deleted_pending_deal(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=now - timedelta(minutes=5),
        )
        await deal_repo.soft_delete(deal.id)

        result = await service.expire_pending_deals(now=now)

        assert result.expired_count == 0
        assert deal.id not in result.deal_ids

        fresh = await deal_repo.get_by_id(deal.id)
        assert fresh is not None
        assert fresh.status == DealStatus.PENDING_PARTNER
        assert fresh.is_deleted is True


# ---------------------------------------------------------------------------
# Limit
# ---------------------------------------------------------------------------


class TestExpirePendingDealsLimit:
    async def test_respects_limit(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        now = datetime.now(UTC)
        for offset in range(5):
            await _seed_deal(
                deal_repo,
                creator_id=creator_user,
                expires_at=now - timedelta(minutes=5 + offset),
            )

        result = await service.expire_pending_deals(now=now, limit=2)

        assert result.expired_count == 2
        assert len(result.deal_ids) == 2

    async def test_default_now_is_used_when_none(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
    ) -> None:
        """``now=None`` should fall back to ``datetime.now(UTC)`` and
        still expire deals whose ``expires_at`` is in the past."""
        deal = await _seed_deal(
            deal_repo,
            creator_id=creator_user,
            expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )

        result = await service.expire_pending_deals()

        assert result.expired_count == 1
        assert result.deal_ids == [deal.id]


# ---------------------------------------------------------------------------
# Service does not commit
# ---------------------------------------------------------------------------


class TestExpirePendingDealsNoImplicitCommit:
    async def test_rollback_undoes_status_and_event(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """A caller-level rollback after ``expire_pending_deals`` must
        undo both the ``EXPIRED`` status flip and the ``expired``
        event row, while leaving the pre-committed creator and the
        deal itself (now reverted to ``pending_partner``) intact.
        """
        now = datetime.now(UTC)

        async with session_factory() as s:
            user_repo = UserRepository(s)
            await user_repo.create_user(user_id=_CREATOR_ID, username="creator")
            deal_repo = DealRepository(s)
            deal = await _seed_deal(
                deal_repo,
                creator_id=_CREATOR_ID,
                expires_at=now - timedelta(minutes=1),
            )
            deal_id = deal.id
            await s.commit()

        async with session_factory() as s:
            deal_repo = DealRepository(s)
            service = DealService(
                deal_repo,
                commission_pct=Decimal("3.00"),
                min_deal_amount_usdt=Decimal("1"),
                max_deal_amount_usdt=Decimal("100000"),
                deal_timeout_minutes=15,
            )
            result = await service.expire_pending_deals(now=now)
            assert result.expired_count == 1
            assert result.deal_ids == [deal_id]

            mid = await deal_repo.get_by_id(deal_id)
            assert mid is not None
            assert mid.status == DealStatus.EXPIRED

            mid_events = await deal_repo.list_events(deal_id)
            assert any(e.event_type == "expired" for e in mid_events)

            await s.rollback()

        async with session_factory() as s2:
            deal_repo2 = DealRepository(s2)
            fresh = await deal_repo2.get_by_id(deal_id)
            assert fresh is not None
            assert fresh.status == DealStatus.PENDING_PARTNER
            assert fresh.cancelled_at is None
            assert fresh.cancellation_reason is None

            events = await deal_repo2.list_events(deal_id)
            assert all(e.event_type != "expired" for e in events)
