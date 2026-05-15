"""Unit tests for :class:`~src.core.repositories.wallet_repo.WalletRepository`.

The fixture setup mirrors :mod:`tests.unit.test_repositories_user`:
an in-memory ``aiosqlite`` engine with a ``StaticPool`` is materialised
per test via ``Base.metadata.create_all``. Each test starts from a
clean schema and disposes of the engine on teardown.

We only verify the *contract* of the repository (lookup, creation,
get-or-create idempotency, no implicit commit, Decimal defaults from
the server-side defaults). The shape of the table itself is covered in
``tests/unit/test_models_user_wallet.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal

import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import src.core.models  # noqa: F401  # registers User/Wallet in Base.metadata
from src.core.models import User, Wallet
from src.core.repositories.user_repo import UserRepository
from src.core.repositories.wallet_repo import WalletRepository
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
async def repo(session: AsyncSession) -> WalletRepository:
    """Repository under test, bound to the per-test session."""
    return WalletRepository(session)


@pytest_asyncio.fixture
async def user_repo(session: AsyncSession) -> UserRepository:
    """User repository for prerequisites (FK ``wallets.user_id -> users.id``)."""
    return UserRepository(session)


async def _make_user(user_repo: UserRepository, user_id: int) -> User:
    """Create the parent user so the wallet FK can be satisfied."""
    return await user_repo.create_user(user_id=user_id, username=f"u{user_id}")


# ---------------------------------------------------------------------------
# create_wallet
# ---------------------------------------------------------------------------


class TestCreateWallet:
    async def test_creates_wallet_for_existing_user(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1001)

        wallet = await repo.create_wallet(1001)

        assert isinstance(wallet, Wallet)
        assert wallet.user_id == 1001

    async def test_monetary_server_defaults_are_zero(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1002)

        wallet = await repo.create_wallet(1002)

        assert isinstance(wallet.balance_usdt, Decimal)
        assert isinstance(wallet.frozen_usdt, Decimal)
        assert isinstance(wallet.total_deposited_usdt, Decimal)
        assert isinstance(wallet.total_withdrawn_usdt, Decimal)
        assert wallet.balance_usdt == Decimal("0")
        assert wallet.frozen_usdt == Decimal("0")
        assert wallet.total_deposited_usdt == Decimal("0")
        assert wallet.total_withdrawn_usdt == Decimal("0")

    async def test_timestamps_are_populated(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 1003)

        wallet = await repo.create_wallet(1003)

        assert wallet.created_at is not None
        assert wallet.updated_at is not None


# ---------------------------------------------------------------------------
# get_by_user_id
# ---------------------------------------------------------------------------


class TestGetByUserId:
    async def test_returns_existing_wallet(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 2001)
        created = await repo.create_wallet(2001)

        found = await repo.get_by_user_id(2001)

        assert found is not None
        assert found.user_id == created.user_id
        assert found.balance_usdt == Decimal("0")

    async def test_returns_none_when_missing(self, repo: WalletRepository) -> None:
        assert await repo.get_by_user_id(9999) is None


# ---------------------------------------------------------------------------
# get_by_user_id_for_update
# ---------------------------------------------------------------------------


class TestGetByUserIdForUpdate:
    async def test_returns_existing_wallet(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 3001)
        await repo.create_wallet(3001)

        wallet = await repo.get_by_user_id_for_update(3001)

        assert wallet is not None
        assert wallet.user_id == 3001

    async def test_returns_none_when_missing(self, repo: WalletRepository) -> None:
        assert await repo.get_by_user_id_for_update(404) is None


# ---------------------------------------------------------------------------
# get_or_create_wallet
# ---------------------------------------------------------------------------


class TestGetOrCreateWallet:
    async def test_creates_when_missing(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
    ) -> None:
        await _make_user(user_repo, 4001)
        assert await repo.get_by_user_id(4001) is None

        wallet = await repo.get_or_create_wallet(4001)

        assert wallet.user_id == 4001
        # The wallet is now persisted in the session.
        assert (await repo.get_by_user_id(4001)) is not None

    async def test_returns_existing_without_duplicating(
        self,
        repo: WalletRepository,
        user_repo: UserRepository,
        session: AsyncSession,
    ) -> None:
        await _make_user(user_repo, 4002)
        original = await repo.create_wallet(4002)

        second = await repo.get_or_create_wallet(4002)

        assert second.user_id == original.user_id
        # Identity-map: same Python object returned.
        assert second is original

        # And the underlying table still has exactly one row for 4002.
        rows = await repo.list_all(limit=100, offset=0)
        assert sum(1 for w in rows if w.user_id == 4002) == 1
        # Silence unused-fixture lint.
        _ = session


# ---------------------------------------------------------------------------
# No implicit commit
# ---------------------------------------------------------------------------


class TestNoImplicitCommit:
    """Repositories must never commit on their own.

    If wallet creation slipped a commit, rolling back the surrounding
    session would not undo the write. We verify by mutating, rolling back,
    and asserting the rows are gone when reopening the connection.
    """

    async def test_create_wallet_is_rolled_back_without_commit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            user_repo = UserRepository(s)
            wallet_repo = WalletRepository(s)
            await user_repo.create_user(user_id=42, username="ghost")
            await s.commit()

        async with session_factory() as s:
            wallet_repo = WalletRepository(s)
            await wallet_repo.create_wallet(42)
            assert (await wallet_repo.get_by_user_id(42)) is not None
            await s.rollback()

        async with session_factory() as s2:
            wallet_repo2 = WalletRepository(s2)
            assert await wallet_repo2.get_by_user_id(42) is None

    async def test_get_or_create_wallet_is_rolled_back_without_commit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            user_repo = UserRepository(s)
            await user_repo.create_user(user_id=43, username="ghost2")
            await s.commit()

        async with session_factory() as s:
            wallet_repo = WalletRepository(s)
            await wallet_repo.get_or_create_wallet(43)
            assert (await wallet_repo.get_by_user_id(43)) is not None
            await s.rollback()

        async with session_factory() as s2:
            wallet_repo2 = WalletRepository(s2)
            assert await wallet_repo2.get_by_user_id(43) is None


# ---------------------------------------------------------------------------
# Generic plumbing smoke checks
# ---------------------------------------------------------------------------


class TestBaseRepositoryGeneric:
    async def test_wallet_repository_resolved_model(self) -> None:
        assert WalletRepository.model is Wallet
