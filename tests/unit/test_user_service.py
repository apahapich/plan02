"""Unit tests for :class:`~src.core.services.user_service.UserService`.

Fixture setup follows the same pattern as
``tests/unit/test_repositories_user.py`` / ``test_repositories_wallet.py``:
an in-memory ``aiosqlite`` engine with a ``StaticPool``, schema
materialised through ``Base.metadata.create_all``, and per-test
disposal. The service is exercised against real
:class:`UserRepository` and :class:`WalletRepository` instances.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import src.core.models  # noqa: F401  # registers User/Wallet in Base.metadata
from src.core.models import User
from src.core.repositories.user_repo import UserRepository
from src.core.repositories.wallet_repo import WalletRepository
from src.core.services.user_service import (
    TelegramUserData,
    UserRegistrationResult,
    UserService,
)
from src.db.base import Base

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
    return async_sessionmaker(bind=engine, expire_on_commit=False, class_=AsyncSession)


@pytest_asyncio.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as s:
        try:
            yield s
        finally:
            await s.rollback()


@pytest_asyncio.fixture
async def service(session: AsyncSession) -> UserService:
    """Service under test, wired to real repositories on a shared session."""
    return UserService(
        user_repo=UserRepository(session),
        wallet_repo=WalletRepository(session),
    )


# ---------------------------------------------------------------------------
# TelegramUserData validation
# ---------------------------------------------------------------------------


class TestTelegramUserDataValidation:
    def test_minimal_payload_is_valid(self) -> None:
        data = TelegramUserData(user_id=1)
        assert data.user_id == 1
        assert data.username is None
        assert data.is_premium is False

    def test_rejects_zero_user_id(self) -> None:
        with pytest.raises(ValidationError):
            TelegramUserData(user_id=0)

    def test_rejects_negative_user_id(self) -> None:
        with pytest.raises(ValidationError):
            TelegramUserData(user_id=-5)

    def test_rejects_self_referral(self) -> None:
        with pytest.raises(ValidationError):
            TelegramUserData(user_id=10, referrer_id=10)

    def test_allows_referrer_other_than_self(self) -> None:
        data = TelegramUserData(user_id=10, referrer_id=11)
        assert data.referrer_id == 11

    def test_allows_no_referrer(self) -> None:
        data = TelegramUserData(user_id=10, referrer_id=None)
        assert data.referrer_id is None

    def test_accepts_username_with_at(self) -> None:
        # Normalisation happens in the service / repo layer, not in the DTO.
        data = TelegramUserData(user_id=1, username="@alice")
        assert data.username == "@alice"


# ---------------------------------------------------------------------------
# register_or_update_user - first-time registration
# ---------------------------------------------------------------------------


class TestRegisterNewUser:
    async def test_creates_user_and_wallet(self, service: UserService) -> None:
        result = await service.register_or_update_user(
            TelegramUserData(
                user_id=1001,
                username="@Alice",
                first_name="Alice",
                last_name="Anderson",
                language_code="en",
                is_premium=True,
            )
        )

        assert isinstance(result, UserRegistrationResult)
        assert isinstance(result.user, User)
        assert result.is_new_user is True
        assert result.is_new_wallet is True
        assert result.user.id == 1001
        assert result.user.username == "Alice"  # ``@`` stripped on insert
        assert result.user.first_name == "Alice"
        assert result.user.last_name == "Anderson"
        assert result.user.language_code == "en"
        assert result.user.is_premium is True
        assert result.wallet.user_id == 1001

    async def test_referrer_id_persisted_on_new_user(
        self, service: UserService
    ) -> None:
        await service.register_or_update_user(TelegramUserData(user_id=1, username="ref"))

        result = await service.register_or_update_user(
            TelegramUserData(user_id=2, username="me", referrer_id=1)
        )

        assert result.is_new_user is True
        assert result.user.referrer_id == 1


# ---------------------------------------------------------------------------
# register_or_update_user - idempotency / updates
# ---------------------------------------------------------------------------


class TestRegisterExistingUser:
    async def test_second_call_does_not_create_duplicates(
        self,
        service: UserService,
        session: AsyncSession,
    ) -> None:
        await service.register_or_update_user(
            TelegramUserData(user_id=1, username="alice", first_name="Alice")
        )
        result = await service.register_or_update_user(
            TelegramUserData(user_id=1, username="alice", first_name="Alice")
        )

        assert result.is_new_user is False
        assert result.is_new_wallet is False

        users = await UserRepository(session).list_all(limit=100)
        wallets = await WalletRepository(session).list_all(limit=100)
        assert [u.id for u in users] == [1]
        assert [w.user_id for w in wallets] == [1]

    async def test_second_call_updates_mutable_fields(
        self, service: UserService
    ) -> None:
        await service.register_or_update_user(
            TelegramUserData(
                user_id=1,
                username="@old_name",
                first_name="Old",
                last_name="Name",
                language_code="ru",
                is_premium=False,
            )
        )

        result = await service.register_or_update_user(
            TelegramUserData(
                user_id=1,
                username="@new_name",
                first_name="New",
                last_name="Surname",
                language_code="en",
                is_premium=True,
            )
        )

        assert result.is_new_user is False
        assert result.user.username == "new_name"
        assert result.user.first_name == "New"
        assert result.user.last_name == "Surname"
        assert result.user.language_code == "en"
        assert result.user.is_premium is True

    async def test_second_call_does_not_change_referrer_id(
        self, service: UserService
    ) -> None:
        await service.register_or_update_user(TelegramUserData(user_id=1, username="ref1"))
        await service.register_or_update_user(TelegramUserData(user_id=2, username="ref2"))

        # First contact records referrer_id = 1.
        first = await service.register_or_update_user(
            TelegramUserData(user_id=99, username="me", referrer_id=1)
        )
        assert first.user.referrer_id == 1

        # A later contact with a *different* referrer must NOT overwrite it.
        second = await service.register_or_update_user(
            TelegramUserData(user_id=99, username="me", referrer_id=2)
        )
        assert second.is_new_user is False
        assert second.user.referrer_id == 1

    async def test_second_call_does_not_clear_referrer_when_missing(
        self, service: UserService
    ) -> None:
        await service.register_or_update_user(TelegramUserData(user_id=1, username="ref"))
        first = await service.register_or_update_user(
            TelegramUserData(user_id=99, username="me", referrer_id=1)
        )
        assert first.user.referrer_id == 1

        second = await service.register_or_update_user(
            TelegramUserData(user_id=99, username="me", referrer_id=None)
        )
        assert second.user.referrer_id == 1


# ---------------------------------------------------------------------------
# Wallet bootstrap when user already exists
# ---------------------------------------------------------------------------


class TestWalletBootstrap:
    async def test_creates_wallet_for_existing_walletless_user(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        # Stage 1: user exists, wallet deliberately not created.
        async with session_factory() as s:
            await UserRepository(s).create_user(user_id=42, username="orphan")
            await s.commit()
            assert await WalletRepository(s).get_by_user_id(42) is None

        # Stage 2: service should detect the missing wallet and create it.
        async with session_factory() as s:
            service = UserService(
                user_repo=UserRepository(s),
                wallet_repo=WalletRepository(s),
            )
            result = await service.register_or_update_user(
                TelegramUserData(user_id=42, username="orphan")
            )
            assert result.is_new_user is False
            assert result.is_new_wallet is True
            assert result.wallet.user_id == 42
            await s.commit()

        # Stage 3: the wallet is now visible to a fresh session.
        async with session_factory() as s:
            assert await WalletRepository(s).get_by_user_id(42) is not None


# ---------------------------------------------------------------------------
# No implicit commit
# ---------------------------------------------------------------------------


class TestNoImplicitCommit:
    """Services must never commit on their own."""

    async def test_register_is_rolled_back_without_commit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            service = UserService(
                user_repo=UserRepository(s),
                wallet_repo=WalletRepository(s),
            )
            await service.register_or_update_user(
                TelegramUserData(user_id=42, username="ghost")
            )
            assert (await UserRepository(s).get_by_id(42)) is not None
            assert (await WalletRepository(s).get_by_user_id(42)) is not None
            await s.rollback()

        async with session_factory() as s2:
            assert await UserRepository(s2).get_by_id(42) is None
            assert await WalletRepository(s2).get_by_user_id(42) is None


# ---------------------------------------------------------------------------
# get_user_profile
# ---------------------------------------------------------------------------


class TestGetUserProfile:
    async def test_returns_user_when_present(self, service: UserService) -> None:
        await service.register_or_update_user(
            TelegramUserData(user_id=7, username="seven")
        )

        user = await service.get_user_profile(7)

        assert user is not None
        assert user.id == 7
        assert user.username == "seven"

    async def test_returns_none_when_absent(self, service: UserService) -> None:
        assert await service.get_user_profile(404) is None
