"""Unit tests for :func:`expire_pending_deals_job`.

The happy-path tests run the job against a real in-memory SQLite
session factory (same pattern as
``tests/unit/test_deal_expiration_service.py``), so the
session-opening / commit / close path is exercised end-to-end. The
failure-path tests inject a fake session factory whose session
``commit`` raises, so we can verify that ``rollback`` and ``close``
were called and that the exception propagates.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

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
from src.core.models import DealCreatorRole, DealStatus
from src.core.repositories.deal_repo import DealRepository
from src.core.repositories.user_repo import UserRepository
from src.core.scheduler import expire_pending_deals_job
from src.core.scheduler.deal_timeout import (
    expire_pending_deals_job as expire_pending_deals_job_direct,
)
from src.core.services.deal_service import ExpirePendingDealsResult
from src.db.base import Base

_CREATOR_ID = 1001


# ---------------------------------------------------------------------------
# Real-engine fixtures (happy-path coverage)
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


async def _seed_pending_deal(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    creator_id: int,
    expires_at: datetime,
) -> Any:
    """Seed a creator user and one ``pending_partner`` deal, then commit.

    The job opens its own session, so we must commit the seed data
    here for it to be visible.
    """
    async with session_factory() as s:
        await UserRepository(s).create_user(user_id=creator_id, username="creator")
        deal = await DealRepository(s).create_deal(
            creator_id=creator_id,
            creator_role=DealCreatorRole.BUYER,
            amount_usdt=Decimal("10.00"),
            commission_pct=Decimal("3.00"),
            creator_commission_share=Decimal("50.00"),
            terms="Default test terms long enough to be plausible.",
            deeplink_token=f"tok-{creator_id}-{int(expires_at.timestamp())}",
            expires_at=expires_at,
        )
        deal_id = deal.id
        await s.commit()
    return deal_id


# ---------------------------------------------------------------------------
# Happy path against a real SQLite engine
# ---------------------------------------------------------------------------


class TestExpirePendingDealsJobHappyPath:
    async def test_returns_expire_pending_deals_result(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """The job returns the same dataclass as the underlying service."""
        now = datetime.now(UTC)
        await _seed_pending_deal(
            session_factory,
            creator_id=_CREATOR_ID,
            expires_at=now - timedelta(minutes=1),
        )

        result = await expire_pending_deals_job(session_factory)

        assert isinstance(result, ExpirePendingDealsResult)
        assert result.expired_count == 1
        assert len(result.deal_ids) == 1

    async def test_returns_zero_when_nothing_to_expire(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        result = await expire_pending_deals_job(session_factory)

        assert result.expired_count == 0
        assert result.deal_ids == []

    async def test_commits_on_success(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """A fresh session must see the deal as ``EXPIRED`` after the job."""
        now = datetime.now(UTC)
        deal_id = await _seed_pending_deal(
            session_factory,
            creator_id=_CREATOR_ID,
            expires_at=now - timedelta(minutes=1),
        )

        await expire_pending_deals_job(session_factory)

        async with session_factory() as s:
            fresh = await DealRepository(s).get_by_id(deal_id)
        assert fresh is not None
        assert fresh.status == DealStatus.EXPIRED
        assert fresh.cancellation_reason == "expired_waiting_partner"

    async def test_uses_provided_session_factory(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        """The injected factory is the one that opens the session.

        Wrapping it in a callable that records every invocation lets us
        assert the job did not silently fall back to
        :func:`get_session_factory`.
        """
        calls: list[None] = []

        def tracking_factory() -> AsyncSession:
            calls.append(None)
            return session_factory()

        await expire_pending_deals_job(tracking_factory)  # type: ignore[arg-type]

        assert len(calls) == 1

    async def test_respects_limit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        now = datetime.now(UTC)
        async with session_factory() as s:
            await UserRepository(s).create_user(user_id=_CREATOR_ID, username="creator")
            repo = DealRepository(s)
            for offset in range(3):
                await repo.create_deal(
                    creator_id=_CREATOR_ID,
                    creator_role=DealCreatorRole.BUYER,
                    amount_usdt=Decimal("10.00"),
                    commission_pct=Decimal("3.00"),
                    creator_commission_share=Decimal("50.00"),
                    terms="Default test terms long enough to be plausible.",
                    deeplink_token=f"tok-limit-{offset}",
                    expires_at=now - timedelta(minutes=5 + offset),
                )
            await s.commit()

        result = await expire_pending_deals_job(session_factory, limit=2)

        assert result.expired_count == 2


# ---------------------------------------------------------------------------
# Failure path: rollback on exception
# ---------------------------------------------------------------------------


class _FakeSession:
    """Minimal :class:`AsyncSession` stand-in for the failure-path test.

    Records every transactional method invocation so the test can
    assert ordering. ``commit`` raises by default to simulate a
    flush-time failure (e.g. integrity error, deadlock).
    """

    def __init__(
        self,
        *,
        commit_exc: BaseException | None = None,
        list_exc: BaseException | None = None,
    ) -> None:
        self.commit_exc = commit_exc
        self.list_exc = list_exc
        self.commit_called = False
        self.rollback_called = False
        self.close_called = False

    async def commit(self) -> None:
        self.commit_called = True
        if self.commit_exc is not None:
            raise self.commit_exc

    async def rollback(self) -> None:
        self.rollback_called = True

    async def close(self) -> None:
        self.close_called = True


class _SpyDealRepo:
    """Repository spy whose ``list_expired_pending`` may raise.

    Returns an empty list by default so the surrounding
    ``DealService.expire_pending_deals`` short-circuits cleanly when
    the test does not want to simulate a query failure.
    """

    def __init__(
        self,
        session: _FakeSession,
        *,
        list_exc: BaseException | None = None,
    ) -> None:
        self.session = session
        self._list_exc = list_exc

    async def list_expired_pending(
        self,
        now: datetime,  # noqa: ARG002
        limit: int = 100,  # noqa: ARG002
    ) -> list[Any]:
        if self._list_exc is not None:
            raise self._list_exc
        return []


class TestExpirePendingDealsJobFailurePath:
    async def test_rolls_back_on_repository_exception(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failure inside the service must trigger ``rollback`` + ``close``.

        We monkey-patch :class:`DealRepository` at the module level
        (where the job imports it) so the service receives a spy whose
        ``list_expired_pending`` raises. The job must then roll back
        and re-raise.
        """
        boom = RuntimeError("simulated DB failure")
        fake_session = _FakeSession()

        def fake_factory() -> _FakeSession:
            return fake_session

        monkeypatch.setattr(
            "src.core.scheduler.deal_timeout.DealRepository",
            lambda session: _SpyDealRepo(session, list_exc=boom),
        )

        with pytest.raises(RuntimeError, match="simulated DB failure"):
            await expire_pending_deals_job_direct(fake_factory)  # type: ignore[arg-type]

        assert fake_session.rollback_called is True
        assert fake_session.close_called is True
        assert fake_session.commit_called is False

    async def test_rolls_back_on_commit_exception(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failure inside ``commit`` itself must still trigger rollback."""
        boom = RuntimeError("commit failed")
        fake_session = _FakeSession(commit_exc=boom)

        def fake_factory() -> _FakeSession:
            return fake_session

        monkeypatch.setattr(
            "src.core.scheduler.deal_timeout.DealRepository",
            lambda session: _SpyDealRepo(session),
        )

        with pytest.raises(RuntimeError, match="commit failed"):
            await expire_pending_deals_job_direct(fake_factory)  # type: ignore[arg-type]

        assert fake_session.commit_called is True
        assert fake_session.rollback_called is True
        assert fake_session.close_called is True


# ---------------------------------------------------------------------------
# Default factory fallback
# ---------------------------------------------------------------------------


class TestExpirePendingDealsJobDefaultFactory:
    async def test_uses_get_session_factory_when_none(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """``session_factory=None`` should fall back to the cached process-wide
        factory exposed via :func:`src.db.session.get_session_factory`.

        Patching the symbol *as imported by* :mod:`deal_timeout` is
        enough; the production cached one would otherwise need a live
        PostgreSQL.
        """
        calls: list[None] = []

        def patched_get_session_factory() -> async_sessionmaker[AsyncSession]:
            calls.append(None)
            return session_factory

        monkeypatch.setattr(
            "src.core.scheduler.deal_timeout.get_session_factory",
            patched_get_session_factory,
        )

        result = await expire_pending_deals_job_direct(None)

        assert isinstance(result, ExpirePendingDealsResult)
        assert calls == [None]
