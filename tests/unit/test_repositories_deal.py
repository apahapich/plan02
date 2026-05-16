"""Unit tests for :class:`~src.core.repositories.deal_repo.DealRepository`.

The fixture setup mirrors ``tests/unit/test_repositories_user.py`` and
``tests/unit/test_repositories_wallet.py``: a fresh in-memory
``aiosqlite`` engine with a ``StaticPool`` is materialised per test
through ``Base.metadata.create_all``. Each test starts from a clean
schema and disposes of the engine on teardown.

We only verify the *contract* of the repository (lookup, creation,
status transitions, soft-delete, list filters / ordering, no implicit
commit). The shape of the tables themselves is covered in
``tests/unit/test_models_deal.py``.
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
from src.db.base import Base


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
async def repo(session: AsyncSession) -> DealRepository:
    """Repository under test, bound to the per-test session."""
    return DealRepository(session)


@pytest_asyncio.fixture
async def user_repo(session: AsyncSession) -> UserRepository:
    """User repository for prerequisites (FK ``deals.creator_id -> users.id``)."""
    return UserRepository(session)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _utcnow() -> datetime:
    """Return a tz-aware UTC datetime for fixture timestamps."""
    return datetime.now(UTC)


def _token() -> str:
    """Return a fresh, unique deeplink token for tests."""
    return f"tok-{uuid.uuid4().hex}"


async def _make_user(user_repo: UserRepository, user_id: int) -> None:
    """Create the parent user so the deal FK can be satisfied."""
    await user_repo.create_user(user_id=user_id, username=f"u{user_id}")


async def _make_deal(
    repo: DealRepository,
    user_repo: UserRepository,
    *,
    creator_id: int = 1001,
    creator_role: DealCreatorRole = DealCreatorRole.BUYER,
    amount_usdt: Decimal = Decimal("10.00"),
    commission_pct: Decimal = Decimal("3.00"),
    creator_commission_share: Decimal = Decimal("50.00"),
    terms: str = "Default test terms long enough to be plausible.",
    deeplink_token: str | None = None,
    expires_at: datetime | None = None,
    status: DealStatus = DealStatus.PENDING_PARTNER,
    ensure_user: bool = True,
) -> Deal:
    """Convenience factory to spin up a deal with sensible defaults."""
    if ensure_user and (await user_repo.get_by_id(creator_id)) is None:
        await _make_user(user_repo, creator_id)
    return await repo.create_deal(
        creator_id=creator_id,
        creator_role=creator_role,
        amount_usdt=amount_usdt,
        commission_pct=commission_pct,
        creator_commission_share=creator_commission_share,
        terms=terms,
        deeplink_token=deeplink_token or _token(),
        expires_at=expires_at or (_utcnow() + timedelta(minutes=15)),
        status=status,
    )


# ---------------------------------------------------------------------------
# create_deal
# ---------------------------------------------------------------------------


class TestCreateDeal:
    async def test_creates_deal_with_required_fields(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1001)
        token = _token()
        expires = _utcnow() + timedelta(minutes=15)

        deal = await repo.create_deal(
            creator_id=1001,
            creator_role=DealCreatorRole.BUYER,
            amount_usdt=Decimal("123.45000000"),
            commission_pct=Decimal("3.00"),
            creator_commission_share=Decimal("50.00"),
            terms="Buyer pays 123 USDT, seller delivers code.",
            deeplink_token=token,
            expires_at=expires,
        )

        assert isinstance(deal, Deal)
        assert isinstance(deal.id, uuid.UUID)
        assert deal.creator_id == 1001
        assert deal.partner_id is None
        assert deal.creator_role == DealCreatorRole.BUYER
        assert deal.amount_usdt == Decimal("123.45000000")
        assert deal.commission_pct == Decimal("3.00")
        assert deal.creator_commission_share == Decimal("50.00")
        assert deal.terms == "Buyer pays 123 USDT, seller delivers code."
        assert deal.deeplink_token == token
        assert deal.status == DealStatus.PENDING_PARTNER
        assert deal.is_deleted is False
        assert deal.created_at is not None
        assert deal.updated_at is not None
        assert deal.accepted_at is None
        assert deal.completed_at is None
        assert deal.cancelled_at is None
        assert deal.deleted_at is None

    async def test_default_status_is_pending_partner(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        assert deal.status == DealStatus.PENDING_PARTNER

    async def test_explicit_status_overrides_default(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo, status=DealStatus.DRAFT)

        assert deal.status == DealStatus.DRAFT


# ---------------------------------------------------------------------------
# get_by_id
# ---------------------------------------------------------------------------


class TestGetById:
    async def test_returns_existing_deal(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        created = await _make_deal(repo, user_repo)

        found = await repo.get_by_id(created.id)

        assert found is not None
        assert found.id == created.id
        assert found.deeplink_token == created.deeplink_token

    async def test_returns_none_when_missing(self, repo: DealRepository) -> None:
        assert await repo.get_by_id(uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# get_by_deeplink_token
# ---------------------------------------------------------------------------


class TestGetByDeeplinkToken:
    async def test_returns_existing_deal(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        token = _token()
        created = await _make_deal(repo, user_repo, deeplink_token=token)

        found = await repo.get_by_deeplink_token(token)

        assert found is not None
        assert found.id == created.id

    async def test_returns_none_for_unknown_token(self, repo: DealRepository) -> None:
        assert await repo.get_by_deeplink_token("does-not-exist") is None


# ---------------------------------------------------------------------------
# get_by_deeplink_token_for_update
# ---------------------------------------------------------------------------


class TestGetByDeeplinkTokenForUpdate:
    """Contract checks for the locking variant of the token lookup.

    We do not assert anything about actual row locking: SQLite (which
    the unit-test suite runs against) silently ignores
    ``SELECT ... FOR UPDATE``. The PostgreSQL lock semantics are
    documented on the repository method and are a production safety
    net only.
    """

    async def test_returns_existing_deal(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        token = _token()
        created = await _make_deal(repo, user_repo, deeplink_token=token)

        found = await repo.get_by_deeplink_token_for_update(token)

        assert found is not None
        assert found.id == created.id
        assert found.deeplink_token == token

    async def test_returns_none_for_unknown_token(self, repo: DealRepository) -> None:
        assert await repo.get_by_deeplink_token_for_update("does-not-exist") is None


# ---------------------------------------------------------------------------
# set_partner
# ---------------------------------------------------------------------------


class TestSetPartner:
    async def test_assigns_partner_id(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo, creator_id=1001)
        await _make_user(user_repo, 2002)

        updated = await repo.set_partner(deal.id, partner_id=2002)

        assert updated is not None
        assert updated.partner_id == 2002

    async def test_returns_none_when_deal_missing(
        self,
        repo: DealRepository,
    ) -> None:
        assert await repo.set_partner(uuid.uuid4(), partner_id=123) is None


# ---------------------------------------------------------------------------
# mark_accepted
# ---------------------------------------------------------------------------


class TestMarkAccepted:
    async def test_sets_partner_status_and_accepted_at(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo, creator_id=1001)
        await _make_user(user_repo, 2002)

        accepted = await repo.mark_accepted(deal.id, partner_id=2002)

        assert accepted is not None
        assert accepted.partner_id == 2002
        assert accepted.status == DealStatus.ACCEPTED
        assert accepted.accepted_at is not None

    async def test_overrides_previous_pending_status(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo, creator_id=1001)
        await _make_user(user_repo, 2002)
        assert deal.status == DealStatus.PENDING_PARTNER

        accepted = await repo.mark_accepted(deal.id, partner_id=2002)

        assert accepted is not None
        assert accepted.status == DealStatus.ACCEPTED

    async def test_returns_none_when_deal_missing(
        self,
        repo: DealRepository,
    ) -> None:
        assert await repo.mark_accepted(uuid.uuid4(), partner_id=2002) is None

    async def test_does_not_commit_automatically(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """Like every repository method, ``mark_accepted`` must not commit.

        We commit the prerequisites (creator user, partner user, deal) in
        a first session, call ``mark_accepted`` in a second session, roll
        that session back, and then verify from a third session that the
        deal is still in ``pending_partner`` without a partner.
        """
        async with session_factory() as s:
            user_repo = UserRepository(s)
            await user_repo.create_user(user_id=1001, username="creator")
            await user_repo.create_user(user_id=2002, username="partner")
            deal_repo = DealRepository(s)
            deal = await deal_repo.create_deal(
                creator_id=1001,
                creator_role=DealCreatorRole.BUYER,
                amount_usdt=Decimal("10.00"),
                commission_pct=Decimal("3.00"),
                creator_commission_share=Decimal("50.00"),
                terms="Default test terms long enough to be plausible.",
                deeplink_token=_token(),
                expires_at=_utcnow() + timedelta(minutes=15),
            )
            deal_id = deal.id
            await s.commit()

        async with session_factory() as s:
            deal_repo = DealRepository(s)
            accepted = await deal_repo.mark_accepted(deal_id, partner_id=2002)
            assert accepted is not None
            assert accepted.status == DealStatus.ACCEPTED
            assert accepted.partner_id == 2002
            await s.rollback()

        async with session_factory() as s2:
            deal_repo2 = DealRepository(s2)
            fresh = await deal_repo2.get_by_id(deal_id)
            assert fresh is not None
            assert fresh.status == DealStatus.PENDING_PARTNER
            assert fresh.partner_id is None
            assert fresh.accepted_at is None


# ---------------------------------------------------------------------------
# update_status
# ---------------------------------------------------------------------------


class TestUpdateStatus:
    async def test_sets_status(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        updated = await repo.update_status(deal.id, DealStatus.ACCEPTED)

        assert updated is not None
        assert updated.status == DealStatus.ACCEPTED

    async def test_returns_none_when_deal_missing(
        self,
        repo: DealRepository,
    ) -> None:
        assert await repo.update_status(uuid.uuid4(), DealStatus.ACCEPTED) is None


# ---------------------------------------------------------------------------
# mark_cancelled
# ---------------------------------------------------------------------------


class TestMarkCancelled:
    async def test_sets_status_timestamp_and_reason(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        cancelled = await repo.mark_cancelled(deal.id, reason="cancelled_by_creator")

        assert cancelled is not None
        assert cancelled.status == DealStatus.CANCELLED
        assert cancelled.cancelled_at is not None
        assert cancelled.cancellation_reason == "cancelled_by_creator"

    async def test_reason_can_be_none(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        cancelled = await repo.mark_cancelled(deal.id)

        assert cancelled is not None
        assert cancelled.status == DealStatus.CANCELLED
        assert cancelled.cancelled_at is not None
        assert cancelled.cancellation_reason is None

    async def test_returns_none_when_deal_missing(
        self,
        repo: DealRepository,
    ) -> None:
        assert await repo.mark_cancelled(uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# mark_completed
# ---------------------------------------------------------------------------


class TestMarkCompleted:
    async def test_sets_status_and_timestamp(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        completed = await repo.mark_completed(deal.id)

        assert completed is not None
        assert completed.status == DealStatus.COMPLETED
        assert completed.completed_at is not None
        assert completed.cancelled_at is None

    async def test_returns_none_when_deal_missing(
        self,
        repo: DealRepository,
    ) -> None:
        assert await repo.mark_completed(uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# soft_delete
# ---------------------------------------------------------------------------


class TestSoftDelete:
    async def test_sets_is_deleted_timestamp_and_admin(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 9999)
        deal = await _make_deal(repo, user_repo)

        deleted = await repo.soft_delete(deal.id, deleted_by_id=9999)

        assert deleted is not None
        assert deleted.is_deleted is True
        assert deleted.deleted_at is not None
        assert deleted.deleted_by_id == 9999

    async def test_supports_system_delete_without_admin(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        deleted = await repo.soft_delete(deal.id)

        assert deleted is not None
        assert deleted.is_deleted is True
        assert deleted.deleted_at is not None
        assert deleted.deleted_by_id is None

    async def test_returns_none_when_deal_missing(
        self,
        repo: DealRepository,
    ) -> None:
        assert await repo.soft_delete(uuid.uuid4()) is None


# ---------------------------------------------------------------------------
# list_by_creator / list_by_partner
# ---------------------------------------------------------------------------


class TestListByCreator:
    async def test_returns_only_creator_deals(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        await _make_user(user_repo, 2)
        d1 = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        d2 = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        await _make_deal(repo, user_repo, creator_id=2, ensure_user=False)

        rows = await repo.list_by_creator(1)

        ids = {d.id for d in rows}
        assert ids == {d1.id, d2.id}

    async def test_excludes_soft_deleted(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        kept = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        deleted = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        await repo.soft_delete(deleted.id)

        rows = await repo.list_by_creator(1)

        assert {d.id for d in rows} == {kept.id}

    async def test_orders_by_created_at_desc(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        first = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        second = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)

        rows = await repo.list_by_creator(1)

        assert {d.id for d in rows} == {first.id, second.id}
        for previous, current in zip(rows, rows[1:], strict=False):
            assert previous.created_at >= current.created_at

    async def test_respects_limit_and_offset(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        for _ in range(5):
            await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)

        page1 = await repo.list_by_creator(1, limit=2, offset=0)
        page2 = await repo.list_by_creator(1, limit=2, offset=2)

        assert len(page1) == 2
        assert len(page2) == 2
        assert {d.id for d in page1}.isdisjoint({d.id for d in page2})


class TestListByPartner:
    async def test_returns_only_partner_deals(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        await _make_user(user_repo, 2)
        await _make_user(user_repo, 3)
        d1 = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        d2 = await _make_deal(repo, user_repo, creator_id=2, ensure_user=False)
        d3 = await _make_deal(repo, user_repo, creator_id=3, ensure_user=False)
        await repo.set_partner(d1.id, partner_id=2)
        await repo.set_partner(d2.id, partner_id=2)

        rows = await repo.list_by_partner(2)

        assert {d.id for d in rows} == {d1.id, d2.id}
        assert d3.id not in {d.id for d in rows}

    async def test_excludes_soft_deleted(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        await _make_user(user_repo, 2)
        d1 = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        d2 = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        await repo.set_partner(d1.id, partner_id=2)
        await repo.set_partner(d2.id, partner_id=2)
        await repo.soft_delete(d2.id)

        rows = await repo.list_by_partner(2)

        assert {d.id for d in rows} == {d1.id}


# ---------------------------------------------------------------------------
# list_active_for_user
# ---------------------------------------------------------------------------


class TestListActiveForUser:
    async def test_includes_creator_and_partner_sides(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        await _make_user(user_repo, 2)
        creator_side = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
        )
        partner_side = await _make_deal(
            repo,
            user_repo,
            creator_id=2,
            ensure_user=False,
        )
        await repo.set_partner(partner_side.id, partner_id=1)

        rows = await repo.list_active_for_user(1)

        assert {d.id for d in rows} == {creator_side.id, partner_side.id}

    async def test_excludes_completed_cancelled_expired_and_deleted(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        kept = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        completed = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
        )
        cancelled = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
        )
        expired = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        deleted = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)

        await repo.mark_completed(completed.id)
        await repo.mark_cancelled(cancelled.id, reason="test")
        await repo.update_status(expired.id, DealStatus.EXPIRED)
        await repo.soft_delete(deleted.id)

        rows = await repo.list_active_for_user(1)

        assert {d.id for d in rows} == {kept.id}

    async def test_includes_each_active_status(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        pending = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        accepted = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)
        in_progress = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
        )
        disputed = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)

        await repo.update_status(accepted.id, DealStatus.ACCEPTED)
        await repo.update_status(in_progress.id, DealStatus.IN_PROGRESS)
        await repo.update_status(disputed.id, DealStatus.DISPUTED)

        rows = await repo.list_active_for_user(1)

        assert {d.id for d in rows} == {
            pending.id,
            accepted.id,
            in_progress.id,
            disputed.id,
        }

    async def test_returns_empty_for_non_participant(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)

        rows = await repo.list_active_for_user(99)

        assert rows == []


# ---------------------------------------------------------------------------
# list_expired_pending
# ---------------------------------------------------------------------------


class TestListExpiredPending:
    async def test_returns_only_pending_with_past_expires_at(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        now = _utcnow()
        past_pending = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now - timedelta(minutes=10),
        )
        future_pending = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now + timedelta(minutes=10),
        )
        past_accepted = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now - timedelta(minutes=10),
        )
        await repo.update_status(past_accepted.id, DealStatus.ACCEPTED)

        rows = await repo.list_expired_pending(now)

        ids = {d.id for d in rows}
        assert past_pending.id in ids
        assert future_pending.id not in ids
        assert past_accepted.id not in ids

    async def test_excludes_soft_deleted(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        now = _utcnow()
        kept = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now - timedelta(minutes=5),
        )
        deleted = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now - timedelta(minutes=5),
        )
        await repo.soft_delete(deleted.id)

        rows = await repo.list_expired_pending(now)

        assert {d.id for d in rows} == {kept.id}

    async def test_orders_by_expires_at_asc(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1)
        now = _utcnow()
        older = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now - timedelta(minutes=30),
        )
        newer = await _make_deal(
            repo,
            user_repo,
            creator_id=1,
            ensure_user=False,
            expires_at=now - timedelta(minutes=5),
        )

        rows = await repo.list_expired_pending(now)

        assert [d.id for d in rows] == [older.id, newer.id]


# ---------------------------------------------------------------------------
# add_event / list_events
# ---------------------------------------------------------------------------


class TestAddEvent:
    async def test_creates_event_with_payload(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        event = await repo.add_event(
            deal_id=deal.id,
            event_type="created",
            actor_id=deal.creator_id,
            payload={"foo": "bar", "n": 1},
        )

        assert event.id is not None
        assert event.deal_id == deal.id
        assert event.event_type == "created"
        assert event.actor_id == deal.creator_id
        assert event.payload == {"foo": "bar", "n": 1}
        assert event.created_at is not None

    async def test_supports_system_event_without_actor(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        event = await repo.add_event(deal_id=deal.id, event_type="expired")

        assert event.actor_id is None
        assert event.payload is None


class TestListEvents:
    async def test_returns_events_in_chronological_order(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal = await _make_deal(repo, user_repo)

        first = await repo.add_event(deal.id, "created")
        second = await repo.add_event(deal.id, "partner_joined")
        third = await repo.add_event(deal.id, "accepted")

        rows = await repo.list_events(deal.id)

        assert [e.id for e in rows] == [first.id, second.id, third.id]
        for previous, current in zip(rows, rows[1:], strict=False):
            if previous.created_at == current.created_at:
                assert previous.id <= current.id
            else:
                assert previous.created_at <= current.created_at

    async def test_returns_only_events_of_the_given_deal(
        self,
        repo: DealRepository,
        user_repo: UserRepository,
    ) -> None:
        deal_a = await _make_deal(repo, user_repo)
        deal_b = await _make_deal(repo, user_repo)

        await repo.add_event(deal_a.id, "created")
        await repo.add_event(deal_b.id, "created")
        await repo.add_event(deal_a.id, "accepted")

        rows_a = await repo.list_events(deal_a.id)
        rows_b = await repo.list_events(deal_b.id)

        assert {e.event_type for e in rows_a} == {"created", "accepted"}
        assert {e.event_type for e in rows_b} == {"created"}

    async def test_returns_empty_for_unknown_deal(
        self,
        repo: DealRepository,
    ) -> None:
        rows = await repo.list_events(uuid.uuid4())

        assert rows == []


# ---------------------------------------------------------------------------
# No implicit commit
# ---------------------------------------------------------------------------


class TestNoImplicitCommit:
    """Repositories must never commit on their own.

    We verify that mutations performed inside a session followed by a
    rollback are completely undone, even when both ``create_deal`` and
    ``add_event`` were issued.
    """

    async def test_create_deal_and_add_event_are_rolled_back(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            user_repo = UserRepository(s)
            await user_repo.create_user(user_id=42, username="ghost")
            await s.commit()

        deal_id: uuid.UUID
        async with session_factory() as s:
            deal_repo = DealRepository(s)
            deal = await deal_repo.create_deal(
                creator_id=42,
                creator_role=DealCreatorRole.SELLER,
                amount_usdt=Decimal("1.00"),
                commission_pct=Decimal("3.00"),
                creator_commission_share=Decimal("0.00"),
                terms="Some plausible deal terms for the test.",
                deeplink_token=_token(),
                expires_at=_utcnow() + timedelta(minutes=15),
            )
            deal_id = deal.id
            await deal_repo.add_event(deal.id, "created", actor_id=42)
            assert (await deal_repo.get_by_id(deal_id)) is not None
            assert (await deal_repo.list_events(deal_id))
            await s.rollback()

        async with session_factory() as s2:
            deal_repo2 = DealRepository(s2)
            assert await deal_repo2.get_by_id(deal_id) is None
            assert await deal_repo2.list_events(deal_id) == []


# ---------------------------------------------------------------------------
# Generic plumbing smoke checks
# ---------------------------------------------------------------------------


class TestBaseRepositoryGeneric:
    async def test_deal_repository_resolved_model(self) -> None:
        assert DealRepository.model is Deal


# ---------------------------------------------------------------------------
# Parametrised lookup matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "expect_active"),
    [
        (DealStatus.PENDING_PARTNER, True),
        (DealStatus.ACCEPTED, True),
        (DealStatus.IN_PROGRESS, True),
        (DealStatus.DISPUTED, True),
        (DealStatus.COMPLETED, False),
        (DealStatus.CANCELLED, False),
        (DealStatus.EXPIRED, False),
        (DealStatus.DRAFT, False),
    ],
)
async def test_active_status_matrix(
    repo: DealRepository,
    user_repo: UserRepository,
    status: DealStatus,
    expect_active: bool,
) -> None:
    """``list_active_for_user`` filters precisely by the active status set."""
    await _make_user(user_repo, 1)
    deal = await _make_deal(repo, user_repo, creator_id=1, ensure_user=False)

    if status is not DealStatus.PENDING_PARTNER:
        await repo.update_status(deal.id, status)

    rows = await repo.list_active_for_user(1)
    ids = {d.id for d in rows}

    if expect_active:
        assert deal.id in ids
    else:
        assert deal.id not in ids
