"""Unit tests for :meth:`DealService.accept_deeplink`.

Fixture setup mirrors ``tests/unit/test_deal_service.py``: a fresh
in-memory ``aiosqlite`` engine with a ``StaticPool``, schema
materialised through ``Base.metadata.create_all``, and per-test
disposal. The service is exercised against real
:class:`DealRepository` and :class:`UserRepository` instances on a
shared session. Each test starts from a freshly seeded creator and
partner so the FKs on ``deals.creator_id`` / ``deals.partner_id`` to
``users.id`` are always satisfied.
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
from src.core.exceptions import (
    DealAcceptanceError,
    DealNotFoundError,
    DealValidationError,
    DomainError,
)
from src.core.models import Deal, DealCreatorRole, DealStatus
from src.core.repositories.deal_repo import DealRepository
from src.core.repositories.user_repo import UserRepository
from src.core.services.deal_service import (
    AcceptDealResult,
    DealService,
)
from src.db.base import Base

_CREATOR_ID = 1001
"""Telegram user id of the deal creator across the suite."""

_PARTNER_ID = 2002
"""Telegram user id of the partner accepting the deeplink."""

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


@pytest_asyncio.fixture
async def partner_user(user_repo: UserRepository) -> int:
    """Seed the partner so the FK ``deals.partner_id -> users.id`` holds."""
    await user_repo.create_user(user_id=_PARTNER_ID, username="partner")
    return _PARTNER_ID


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _create_pending_deal(
    service: DealService,
    creator_id: int,
) -> Deal:
    """Run the wizard to completion and return the pending deal."""
    draft = service.start_creation(creator_id)
    draft = service.set_role(draft, DealCreatorRole.BUYER)
    draft = service.set_amount(draft, Decimal("100"))
    draft = service.set_commission_share(draft, 50)
    draft = service.set_terms(draft, _DEFAULT_TERMS)
    result = await service.finalize_creation(draft)
    return result.deal


async def _create_pending_deal_with_token(
    service: DealService,
    creator_id: int,
) -> tuple[Deal, str]:
    """Same as :func:`_create_pending_deal` but also returns the token."""
    draft = service.start_creation(creator_id)
    draft = service.set_role(draft, DealCreatorRole.BUYER)
    draft = service.set_amount(draft, Decimal("100"))
    draft = service.set_commission_share(draft, 50)
    draft = service.set_terms(draft, _DEFAULT_TERMS)
    result = await service.finalize_creation(draft)
    return result.deal, result.deeplink_token


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


class TestAcceptDeeplinkHappyPath:
    async def test_returns_accept_deal_result(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert isinstance(result, AcceptDealResult)

    async def test_deal_partner_id_is_partner(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert result.deal.partner_id == partner_user

    async def test_deal_status_is_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert result.deal.status == DealStatus.ACCEPTED

    async def test_deal_accepted_at_is_set(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert result.deal.accepted_at is not None

    async def test_event_type_is_partner_joined(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert result.event.event_type == "partner_joined"

    async def test_event_actor_id_is_partner(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert result.event.actor_id == partner_user

    async def test_event_payload_carries_old_and_new_status(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        payload = result.event.payload
        assert payload is not None
        assert payload["partner_id"] == partner_user
        assert payload["old_status"] == "pending_partner"
        assert payload["new_status"] == "accepted"

    async def test_event_is_linked_to_the_same_deal(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(token, partner_user)

        assert result.event.deal_id == result.deal.id

    async def test_token_is_stripped(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        result = await service.accept_deeplink(f"   {token}\n", partner_user)

        assert result.deal.status == DealStatus.ACCEPTED
        assert result.deal.partner_id == partner_user

    async def test_explicit_now_in_the_future_is_allowed(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        """``now`` strictly before ``expires_at`` is the happy case."""
        _, token = await _create_pending_deal_with_token(service, creator_user)

        # The wizard sets expires_at = now() + 15 min. Passing now()
        # explicitly means the deal must still be acceptable.
        result = await service.accept_deeplink(token, partner_user, now=datetime.now(UTC))

        assert result.deal.status == DealStatus.ACCEPTED


# ---------------------------------------------------------------------------
# Token validation
# ---------------------------------------------------------------------------


class TestAcceptDeeplinkTokenValidation:
    async def test_empty_token_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        with pytest.raises(DealValidationError):
            await service.accept_deeplink("", partner_user)

    async def test_whitespace_only_token_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        with pytest.raises(DealValidationError):
            await service.accept_deeplink("   \n\t  ", partner_user)

    async def test_non_string_token_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        with pytest.raises(DealValidationError):
            await service.accept_deeplink(123, partner_user)  # type: ignore[arg-type]

    async def test_unknown_token_raises_not_found(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        with pytest.raises(DealNotFoundError):
            await service.accept_deeplink("does-not-exist", partner_user)

    async def test_not_found_is_domain_error(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        with pytest.raises(DomainError):
            await service.accept_deeplink("does-not-exist", partner_user)


# ---------------------------------------------------------------------------
# partner_id validation
# ---------------------------------------------------------------------------


class TestAcceptDeeplinkPartnerIdValidation:
    async def test_zero_partner_id_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        with pytest.raises(DealValidationError):
            await service.accept_deeplink(token, 0)

    async def test_negative_partner_id_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        with pytest.raises(DealValidationError):
            await service.accept_deeplink(token, -1)

    async def test_bool_partner_id_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        """``bool`` is technically a subclass of ``int``; it must be rejected."""
        _, token = await _create_pending_deal_with_token(service, creator_user)

        with pytest.raises(DealValidationError):
            await service.accept_deeplink(token, True)  # type: ignore[arg-type]

    async def test_false_partner_id_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        with pytest.raises(DealValidationError):
            await service.accept_deeplink(token, False)  # type: ignore[arg-type]

    async def test_string_partner_id_raises_validation_error(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        with pytest.raises(DealValidationError):
            await service.accept_deeplink(token, "2002")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Forbidden acceptances (state-based)
# ---------------------------------------------------------------------------


class TestAcceptDeeplinkForbidden:
    async def test_creator_cannot_accept_own_deal(
        self,
        service: DealService,
        creator_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, creator_user)

    async def test_already_accepted_deal_cannot_be_accepted_again(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        user_repo: UserRepository,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)
        await service.accept_deeplink(token, partner_user)
        await user_repo.create_user(user_id=3003, username="other")

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, 3003)

    async def test_completed_deal_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        await deal_repo.mark_completed(deal.id)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user)

    async def test_cancelled_deal_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        await deal_repo.mark_cancelled(deal.id, reason="cancelled_by_creator")

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user)

    async def test_expired_status_deal_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        await deal_repo.update_status(deal.id, DealStatus.EXPIRED)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user)

    async def test_disputed_deal_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        await deal_repo.update_status(deal.id, DealStatus.DISPUTED)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user)

    async def test_in_progress_deal_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        await deal_repo.update_status(deal.id, DealStatus.IN_PROGRESS)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user)

    async def test_soft_deleted_deal_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        await deal_repo.soft_delete(deal.id)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user)

    async def test_expired_by_wall_clock_cannot_be_accepted(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
    ) -> None:
        """``expires_at <= now`` is rejected even if status is still pending."""
        _, token = await _create_pending_deal_with_token(service, creator_user)

        # Push ``now`` past expires_at; default timeout is 15 minutes.
        far_future = datetime.now(UTC) + timedelta(hours=1)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user, now=far_future)

    async def test_expired_boundary_is_inclusive(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        """``expires_at == now`` is rejected (boundary is inclusive)."""
        deal, token = await _create_pending_deal_with_token(service, creator_user)
        fresh = await deal_repo.get_by_id(deal.id)
        assert fresh is not None
        boundary = fresh.expires_at
        # Normalise to tz-aware: SQLite drops the timezone on read.
        if boundary.tzinfo is None:
            boundary = boundary.replace(tzinfo=UTC)

        with pytest.raises(DealAcceptanceError):
            await service.accept_deeplink(token, partner_user, now=boundary)


# ---------------------------------------------------------------------------
# Service does not commit
# ---------------------------------------------------------------------------


class TestAcceptDeeplinkNoImplicitCommit:
    async def test_rollback_undoes_partner_status_and_event(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """A caller-level rollback after ``accept_deeplink`` must undo
        the partner assignment, the status change and the
        ``partner_joined`` event - while keeping the pre-committed
        creator user, partner user and pending deal intact.
        """
        # Stage 1: pre-commit creator, partner and pending deal so they
        # survive the later rollback.
        async with session_factory() as s:
            user_repo = UserRepository(s)
            await user_repo.create_user(user_id=_CREATOR_ID, username="creator")
            await user_repo.create_user(user_id=_PARTNER_ID, username="partner")
            deal_repo = DealRepository(s)
            service = DealService(
                deal_repo,
                commission_pct=Decimal("3.00"),
                min_deal_amount_usdt=Decimal("1"),
                max_deal_amount_usdt=Decimal("100000"),
                deal_timeout_minutes=15,
            )
            deal, token = await _create_pending_deal_with_token(service, _CREATOR_ID)
            deal_id = deal.id
            await s.commit()

        # Stage 2: open a fresh session, accept the deeplink, observe
        # the new state, then roll back without committing.
        async with session_factory() as s:
            deal_repo = DealRepository(s)
            service = DealService(
                deal_repo,
                commission_pct=Decimal("3.00"),
                min_deal_amount_usdt=Decimal("1"),
                max_deal_amount_usdt=Decimal("100000"),
                deal_timeout_minutes=15,
            )
            result = await service.accept_deeplink(token, _PARTNER_ID)
            assert result.deal.status == DealStatus.ACCEPTED
            assert result.deal.partner_id == _PARTNER_ID
            assert result.event.event_type == "partner_joined"
            # The event must be visible to the same session before rollback.
            events = await deal_repo.list_events(deal_id)
            assert any(e.event_type == "partner_joined" for e in events)
            await s.rollback()

        # Stage 3: a fresh session must see the deal back in
        # ``pending_partner`` without a partner and without the
        # ``partner_joined`` event - and the pre-committed users / deal
        # row must still exist.
        async with session_factory() as s2:
            deal_repo2 = DealRepository(s2)
            user_repo2 = UserRepository(s2)
            fresh = await deal_repo2.get_by_id(deal_id)
            assert fresh is not None
            assert fresh.status == DealStatus.PENDING_PARTNER
            assert fresh.partner_id is None
            assert fresh.accepted_at is None

            events = await deal_repo2.list_events(deal_id)
            assert all(e.event_type != "partner_joined" for e in events)

            assert await user_repo2.get_by_id(_CREATOR_ID) is not None
            assert await user_repo2.get_by_id(_PARTNER_ID) is not None

    async def test_unknown_token_does_not_touch_session(
        self,
        service: DealService,
        creator_user: int,
        partner_user: int,
        deal_repo: DealRepository,
    ) -> None:
        """A miss must raise without leaving stray rows behind."""
        deal, _ = await _create_pending_deal_with_token(service, creator_user)
        before = await deal_repo.get_by_id(deal.id)
        assert before is not None
        assert before.status == DealStatus.PENDING_PARTNER

        with pytest.raises(DealNotFoundError):
            await service.accept_deeplink(uuid.uuid4().hex, partner_user)

        after = await deal_repo.get_by_id(deal.id)
        assert after is not None
        assert after.status == DealStatus.PENDING_PARTNER
        assert after.partner_id is None


# ---------------------------------------------------------------------------
# Locking: accept_deeplink must use SELECT ... FOR UPDATE
# ---------------------------------------------------------------------------


class TestAcceptDeeplinkUsesLock:
    """Ensure :meth:`DealService.accept_deeplink` reads through the
    locking lookup, not the plain one.

    SQLite ignores ``FOR UPDATE`` so we cannot observe the lock at
    runtime; instead we wrap the two repository methods on the bound
    instance with spies and verify that the locking one is invoked and
    the plain one is not. This pins the production behaviour (the
    PostgreSQL row lock) at the contract level.
    """

    async def test_lock_method_is_called(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
        partner_user: int,
    ) -> None:
        _, token = await _create_pending_deal_with_token(service, creator_user)

        lock_calls: list[str] = []
        plain_calls: list[str] = []
        original_lock = deal_repo.get_by_deeplink_token_for_update
        original_plain = deal_repo.get_by_deeplink_token

        async def spy_lock(tok: str) -> Deal | None:
            lock_calls.append(tok)
            return await original_lock(tok)

        async def spy_plain(tok: str) -> Deal | None:
            plain_calls.append(tok)
            return await original_plain(tok)

        deal_repo.get_by_deeplink_token_for_update = spy_lock  # type: ignore[method-assign]
        deal_repo.get_by_deeplink_token = spy_plain  # type: ignore[method-assign]

        result = await service.accept_deeplink(token, partner_user)

        assert result.deal.status == DealStatus.ACCEPTED
        assert lock_calls == [token]
        assert plain_calls == []

    async def test_lock_method_is_called_even_on_not_found(
        self,
        service: DealService,
        deal_repo: DealRepository,
        creator_user: int,
        partner_user: int,
    ) -> None:
        """The lock-aware lookup runs *before* we know the token is bad."""
        lock_calls: list[str] = []
        plain_calls: list[str] = []
        original_lock = deal_repo.get_by_deeplink_token_for_update
        original_plain = deal_repo.get_by_deeplink_token

        async def spy_lock(tok: str) -> Deal | None:
            lock_calls.append(tok)
            return await original_lock(tok)

        async def spy_plain(tok: str) -> Deal | None:
            plain_calls.append(tok)
            return await original_plain(tok)

        deal_repo.get_by_deeplink_token_for_update = spy_lock  # type: ignore[method-assign]
        deal_repo.get_by_deeplink_token = spy_plain  # type: ignore[method-assign]

        with pytest.raises(DealNotFoundError):
            await service.accept_deeplink("missing-token", partner_user)

        assert lock_calls == ["missing-token"]
        assert plain_calls == []
