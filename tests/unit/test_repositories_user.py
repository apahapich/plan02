"""Unit tests for :class:`~src.core.repositories.user_repo.UserRepository`.

These tests spin up an in-memory SQLite database via ``aiosqlite``,
materialise the project schema through ``Base.metadata.create_all`` and
exercise the repository through a real :class:`AsyncSession`. A
``StaticPool`` is used so that every session in a test shares the same
underlying connection - otherwise each ``aiosqlite`` connection would
see its own empty ``:memory:`` database.

The intent is to verify the *contract* of the repository (normalisation,
case-insensitive lookups, idempotency of ban/clear, no implicit commit),
not the schema itself - schema-level invariants are covered in
``tests/unit/test_models_user_wallet.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

import src.core.models  # noqa: F401  # registers User/Wallet in Base.metadata
from src.core.models import User
from src.core.repositories.user_repo import UserRepository, _normalize_username
from src.db.base import Base


@pytest_asyncio.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    """Provide a fresh in-memory async engine per test.

    ``StaticPool`` + ``check_same_thread=False`` keep all sessions on the
    same underlying SQLite connection, so the schema and rows we create
    are visible across sessions inside a single test.
    """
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
async def repo(session: AsyncSession) -> UserRepository:
    """Repository under test, bound to the per-test session."""
    return UserRepository(session)


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------


class TestNormalizeUsername:
    def test_strips_leading_at(self) -> None:
        assert _normalize_username("@TestUser") == "TestUser"

    def test_keeps_value_without_at(self) -> None:
        assert _normalize_username("TestUser") == "TestUser"

    def test_strips_surrounding_whitespace(self) -> None:
        assert _normalize_username("  @alice  ") == "alice"

    def test_only_strips_one_at(self) -> None:
        assert _normalize_username("@@odd") == "@odd"

    def test_empty_string(self) -> None:
        assert _normalize_username("") == ""


# ---------------------------------------------------------------------------
# Repository
# ---------------------------------------------------------------------------


class TestCreateUser:
    async def test_creates_minimal_user(self, repo: UserRepository) -> None:
        user = await repo.create_user(user_id=1001)

        assert isinstance(user, User)
        assert user.id == 1001
        assert user.username is None
        assert user.first_name is None
        assert user.is_premium is False
        assert user.is_banned is False
        assert user.profile_views_count == 0
        assert user.registered_at is not None
        assert user.last_seen_at is not None

    async def test_creates_user_with_full_profile(self, repo: UserRepository) -> None:
        user = await repo.create_user(
            user_id=2002,
            username="alice",
            first_name="Alice",
            last_name="Anderson",
            language_code="en",
            is_premium=True,
            referrer_id=None,
        )

        assert user.id == 2002
        assert user.username == "alice"
        assert user.first_name == "Alice"
        assert user.last_name == "Anderson"
        assert user.language_code == "en"
        assert user.is_premium is True

    async def test_normalizes_username_strips_at(self, repo: UserRepository) -> None:
        user = await repo.create_user(user_id=3003, username="@TestUser")

        assert user.username == "TestUser"

    async def test_blank_username_after_strip_becomes_none(
        self, repo: UserRepository
    ) -> None:
        user = await repo.create_user(user_id=4004, username="@")

        assert user.username is None

    async def test_referrer_id_is_persisted(self, repo: UserRepository) -> None:
        referrer = await repo.create_user(user_id=10, username="ref")
        user = await repo.create_user(user_id=11, username="me", referrer_id=referrer.id)

        assert user.referrer_id == referrer.id


class TestGetById:
    async def test_returns_existing_user(self, repo: UserRepository) -> None:
        created = await repo.create_user(user_id=5005, username="bob")

        found = await repo.get_by_id(5005)

        assert found is not None
        assert found.id == created.id
        assert found.username == "bob"

    async def test_returns_none_when_missing(self, repo: UserRepository) -> None:
        assert await repo.get_by_id(9999) is None


class TestGetByUsername:
    async def test_returns_none_for_unknown_username(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        assert await repo.get_by_username("nobody") is None

    async def test_returns_none_for_empty_input(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        assert await repo.get_by_username("") is None
        assert await repo.get_by_username("   ") is None
        assert await repo.get_by_username("@") is None

    async def test_finds_user_without_at(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        found = await repo.get_by_username("alice")

        assert found is not None
        assert found.id == 1

    async def test_finds_user_with_at_prefix(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        found = await repo.get_by_username("@alice")

        assert found is not None
        assert found.id == 1

    async def test_lookup_is_case_insensitive(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="Alice")

        found_upper = await repo.get_by_username("ALICE")
        found_lower = await repo.get_by_username("alice")
        found_mixed = await repo.get_by_username("@aLICe")

        assert found_upper is not None and found_upper.id == 1
        assert found_lower is not None and found_lower.id == 1
        assert found_mixed is not None and found_mixed.id == 1


class TestUpdateLastSeen:
    async def test_updates_existing_user(self, repo: UserRepository) -> None:
        user = await repo.create_user(user_id=1, username="alice")
        original_last_seen = user.last_seen_at

        updated = await repo.update_last_seen(1)

        assert updated is not None
        assert updated.id == 1
        assert updated.last_seen_at is not None
        # last_seen_at must not regress
        assert updated.last_seen_at >= original_last_seen

    async def test_returns_none_for_missing_user(self, repo: UserRepository) -> None:
        assert await repo.update_last_seen(9999) is None


class TestSetBan:
    async def test_sets_all_ban_fields(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=10, username="admin")
        target = await repo.create_user(user_id=20, username="victim")

        assert target.is_banned is False

        banned = await repo.set_ban(user_id=20, banned_by_id=10, reason="spam")

        assert banned is not None
        assert banned.is_banned is True
        assert banned.banned_at is not None
        assert banned.banned_by_id == 10
        assert banned.ban_reason == "spam"

    async def test_supports_system_ban_without_admin(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        banned = await repo.set_ban(user_id=1, banned_by_id=None, reason=None)

        assert banned is not None
        assert banned.is_banned is True
        assert banned.banned_at is not None
        assert banned.banned_by_id is None
        assert banned.ban_reason is None

    async def test_returns_none_for_missing_user(self, repo: UserRepository) -> None:
        assert await repo.set_ban(user_id=404, banned_by_id=1, reason="x") is None


class TestClearBan:
    async def test_clears_all_ban_fields(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=10, username="admin")
        await repo.create_user(user_id=20, username="victim")
        await repo.set_ban(user_id=20, banned_by_id=10, reason="spam")

        cleared = await repo.clear_ban(20)

        assert cleared is not None
        assert cleared.is_banned is False
        assert cleared.banned_at is None
        assert cleared.banned_by_id is None
        assert cleared.ban_reason is None

    async def test_is_idempotent_on_non_banned_user(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        cleared = await repo.clear_ban(1)

        assert cleared is not None
        assert cleared.is_banned is False
        assert cleared.banned_at is None

    async def test_returns_none_for_missing_user(self, repo: UserRepository) -> None:
        assert await repo.clear_ban(404) is None


class TestIncrementProfileViews:
    async def test_increments_by_one(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="alice")

        # Note: SQLAlchemy's identity map makes ``increment_profile_views``
        # return the same in-session ``User`` instance every time, so we
        # must read ``profile_views_count`` between calls rather than
        # buffering the references and asserting at the end.
        first = await repo.increment_profile_views(1)
        assert first is not None
        assert first.profile_views_count == 1

        second = await repo.increment_profile_views(1)
        assert second is not None
        assert second.profile_views_count == 2

        third = await repo.increment_profile_views(1)
        assert third is not None
        assert third.profile_views_count == 3

    async def test_returns_none_for_missing_user(self, repo: UserRepository) -> None:
        assert await repo.increment_profile_views(9999) is None


class TestNoImplicitCommit:
    """Repositories must never commit on their own.

    If a repository commits, then rolling back the surrounding session
    would not undo its writes. We verify this by performing mutations and
    asserting that a rollback wipes them.
    """

    async def test_create_user_is_rolled_back_without_commit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            repo = UserRepository(s)
            await repo.create_user(user_id=42, username="ghost")
            assert (await repo.get_by_id(42)) is not None
            await s.rollback()

        async with session_factory() as s2:
            repo2 = UserRepository(s2)
            assert await repo2.get_by_id(42) is None

    async def test_set_ban_is_rolled_back_without_commit(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            repo = UserRepository(s)
            await repo.create_user(user_id=42, username="ghost")
            await s.commit()

        async with session_factory() as s:
            repo = UserRepository(s)
            await repo.set_ban(user_id=42, banned_by_id=None, reason="test")
            assert (await repo.get_by_id(42)).is_banned is True  # type: ignore[union-attr]
            await s.rollback()

        async with session_factory() as s2:
            repo2 = UserRepository(s2)
            user = await repo2.get_by_id(42)
            assert user is not None
            assert user.is_banned is False

    async def test_increment_profile_views_is_rolled_back(
        self,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        async with session_factory() as s:
            repo = UserRepository(s)
            await repo.create_user(user_id=42, username="ghost")
            await s.commit()

        async with session_factory() as s:
            repo = UserRepository(s)
            await repo.increment_profile_views(42)
            await repo.increment_profile_views(42)
            current = await repo.get_by_id(42)
            assert current is not None and current.profile_views_count == 2
            await s.rollback()

        async with session_factory() as s2:
            repo2 = UserRepository(s2)
            user = await repo2.get_by_id(42)
            assert user is not None
            assert user.profile_views_count == 0


class TestBaseRepositoryGeneric:
    """Smoke checks for the generic plumbing in :class:`BaseRepository`."""

    async def test_user_repository_resolved_model(self) -> None:
        assert UserRepository.model is User

    async def test_list_all_returns_inserted_users(self, repo: UserRepository) -> None:
        await repo.create_user(user_id=1, username="a")
        await repo.create_user(user_id=2, username="b")
        await repo.create_user(user_id=3, username="c")

        rows = await repo.list_all(limit=10, offset=0)
        ids = {u.id for u in rows}

        assert ids == {1, 2, 3}

    async def test_list_all_orders_by_primary_key(self, repo: UserRepository) -> None:
        # Insert out of order; pagination must still surface them in PK order.
        await repo.create_user(user_id=3, username="c")
        await repo.create_user(user_id=1, username="a")
        await repo.create_user(user_id=2, username="b")

        rows = await repo.list_all(limit=10, offset=0)

        assert [u.id for u in rows] == [1, 2, 3]

    async def test_list_all_respects_limit_and_offset(self, repo: UserRepository) -> None:
        for i in range(1, 6):
            await repo.create_user(user_id=i, username=f"u{i}")

        page1 = await repo.list_all(limit=2, offset=0)
        page2 = await repo.list_all(limit=2, offset=2)

        assert [u.id for u in page1] == [1, 2]
        assert [u.id for u in page2] == [3, 4]

    async def test_add_and_delete_via_base_methods(
        self,
        repo: UserRepository,
        session: AsyncSession,
    ) -> None:
        user = User(id=7, username="seven")

        await repo.add(user)
        await repo.flush()
        await repo.refresh(user)
        assert (await repo.get_by_id(7)) is not None

        await repo.delete(user)
        await repo.flush()
        assert await repo.get_by_id(7) is None


@pytest.mark.parametrize(
    ("input_username", "expected_match_query"),
    [
        ("alice", "alice"),
        ("@alice", "alice"),
        ("alice", "@alice"),
        ("Alice", "ALICE"),
        ("Alice", "@alice"),
    ],
)
async def test_username_lookup_matrix(
    repo: UserRepository,
    input_username: str,
    expected_match_query: str,
) -> None:
    """Parametrised sanity matrix for username storage + lookup variations."""
    await repo.create_user(user_id=1, username=input_username)

    found = await repo.get_by_username(expected_match_query)

    assert found is not None
    assert found.id == 1
