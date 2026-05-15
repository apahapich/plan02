"""Integration smoke-test: /start flow end-to-end without Telegram network.

Full local flow under test
--------------------------
1. A fake aiogram user arrives in ``UserRegisterMiddleware``.
2. The middleware uses a real ``AsyncSession`` backed by an in-memory
   SQLite database (no PostgreSQL, no network).
3. Real ``UserRepository``, ``WalletRepository``, and ``UserService``
   run against that session.
4. ``handle_start`` is invoked with the injected ``current_user`` and
   calls ``message.answer(...)`` on a fake message object.
5. After the middleware commits, a fresh session verifies that the
   ``users`` and ``wallets`` rows are durably present.

The production ``src.db.session.async_session`` import inside
``UserRegisterMiddleware`` is replaced via ``monkeypatch`` with a
lightweight context manager that yields a session from the test factory.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.bot.handlers.private.start import handle_start
from src.bot.middlewares.user_register import UserRegisterMiddleware
from src.bot.texts import QUICK_MENU_TITLE, START_WELCOME
from src.core.repositories.user_repo import UserRepository
from src.core.repositories.wallet_repo import WalletRepository
from src.db.base import Base

# ---------------------------------------------------------------------------
# Fake Telegram user (stand-in for aiogram.types.User)
# ---------------------------------------------------------------------------


@dataclass
class FakeAiogramUser:
    """Minimal stand-in for :class:`aiogram.types.User`.

    Only carries the fields that :class:`UserRegisterMiddleware` reads.
    """

    id: int
    is_bot: bool = False
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language_code: str | None = None
    is_premium: bool = False


# ---------------------------------------------------------------------------
# Session context manager that mirrors the production async_session helper
# ---------------------------------------------------------------------------


class _TestSessionCtx:
    """Async context manager that wraps a real ``AsyncSession``.

    Mirrors the contract of ``src.db.session.async_session``:
    * ``__aenter__`` returns the session.
    * ``__aexit__`` rolls back on error then closes; never suppresses.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def __aenter__(self) -> AsyncSession:
        return self._session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> bool:
        if exc_type is not None:
            await self._session.rollback()
        await self._session.close()
        return False


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def session_factory() -> Any:
    """Yield a session factory backed by a fresh in-memory SQLite engine.

    Creates all tables from ``Base.metadata`` before yielding, and drops
    them + disposes the engine on teardown. ``StaticPool`` keeps the
    single in-memory connection alive across sessions so that rows
    committed by the middleware are visible to a subsequent session.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )

    yield factory

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture()
def patched_middleware(
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[UserRegisterMiddleware, async_sessionmaker[AsyncSession]]:
    """Return a ``(middleware, session_factory)`` pair.

    ``src.bot.middlewares.user_register.async_session`` is replaced with
    a callable that returns ``_TestSessionCtx`` backed by ``session_factory``,
    so the middleware writes to the in-memory test database.
    """

    def fake_async_session() -> _TestSessionCtx:
        return _TestSessionCtx(session_factory())

    monkeypatch.setattr(
        "src.bot.middlewares.user_register.async_session",
        fake_async_session,
    )
    return UserRegisterMiddleware(), session_factory


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_fake_message(user_id: int) -> MagicMock:
    """Return a fake :class:`aiogram.types.Message` with an async ``answer``."""
    message = MagicMock()
    message.answer = AsyncMock()
    from_user = MagicMock()
    from_user.id = user_id
    message.from_user = from_user
    return message


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestStartFlow:
    """End-to-end smoke tests for the /start command flow."""

    async def test_new_user_registered_and_handler_answers(
        self,
        patched_middleware: tuple[UserRegisterMiddleware, async_sessionmaker[AsyncSession]],
    ) -> None:
        """Middleware registers the user; handler replies with text + keyboard."""
        middleware, _ = patched_middleware

        tg_user = FakeAiogramUser(
            id=100500,
            username="smoketest",
            first_name="Smoke",
            last_name="Test",
            language_code="en",
            is_premium=False,
        )
        fake_message = _make_fake_message(tg_user.id)
        captured: dict[str, Any] = {}

        async def handler(event: Any, data: dict[str, Any]) -> None:
            captured.update(data)
            await handle_start(fake_message, current_user=data.get("current_user"))

        await middleware(handler, fake_message, {"event_from_user": tg_user})

        # handler called message.answer exactly once
        fake_message.answer.assert_awaited_once()
        call_kwargs: dict[str, Any] = fake_message.answer.call_args.kwargs
        assert call_kwargs.get("reply_markup") is not None
        assert START_WELCOME.format(user_id=tg_user.id)[:10] in call_kwargs["text"]
        assert QUICK_MENU_TITLE in call_kwargs["text"]

    async def test_middleware_injects_user_and_wallet_into_data(
        self,
        patched_middleware: tuple[UserRegisterMiddleware, async_sessionmaker[AsyncSession]],
    ) -> None:
        """Middleware populates ``current_user``, ``current_wallet``, and flags."""
        middleware, _ = patched_middleware

        tg_user = FakeAiogramUser(
            id=200600,
            username="injectme",
            first_name="Inject",
        )
        captured: dict[str, Any] = {}

        async def handler(event: Any, data: dict[str, Any]) -> None:
            captured.update(data)

        await middleware(handler, MagicMock(), {"event_from_user": tg_user})

        assert captured["current_user"].id == tg_user.id
        assert captured["current_wallet"].user_id == tg_user.id
        assert captured["user_registration"].is_new_user is True
        assert captured["user_registration"].is_new_wallet is True
        assert "db_session" in captured
        assert "user_service" in captured

    async def test_user_and_wallet_persisted_after_commit(
        self,
        patched_middleware: tuple[UserRegisterMiddleware, async_sessionmaker[AsyncSession]],
    ) -> None:
        """After middleware commits, rows are visible in a fresh session."""
        middleware, factory = patched_middleware

        tg_user = FakeAiogramUser(
            id=300700,
            username="persist_me",
            first_name="Persist",
            last_name="Me",
            language_code="ru",
            is_premium=True,
        )

        async def handler(event: Any, data: dict[str, Any]) -> None:
            pass

        await middleware(handler, MagicMock(), {"event_from_user": tg_user})

        # open a brand-new session - data must be durable
        async with factory() as new_session:
            user_repo = UserRepository(new_session)
            wallet_repo = WalletRepository(new_session)

            user = await user_repo.get_by_id(tg_user.id)
            wallet = await wallet_repo.get_by_user_id(tg_user.id)

        assert user is not None
        assert user.id == tg_user.id
        assert user.username == "persist_me"
        assert user.first_name == "Persist"
        assert user.last_name == "Me"
        assert user.language_code == "ru"
        assert user.is_premium is True

        assert wallet is not None
        assert wallet.user_id == tg_user.id

    async def test_second_start_does_not_create_duplicate(
        self,
        patched_middleware: tuple[UserRegisterMiddleware, async_sessionmaker[AsyncSession]],
    ) -> None:
        """Calling the flow twice for the same user is idempotent."""
        middleware, factory = patched_middleware

        tg_user = FakeAiogramUser(id=400800, username="idempotent")

        async def handler(event: Any, data: dict[str, Any]) -> None:
            pass

        # first call - new user
        await middleware(handler, MagicMock(), {"event_from_user": tg_user})

        # second call - existing user, no duplicate wallet
        captured: dict[str, Any] = {}

        async def handler2(event: Any, data: dict[str, Any]) -> None:
            captured.update(data)

        await middleware(handler2, MagicMock(), {"event_from_user": tg_user})

        assert captured["user_registration"].is_new_user is False
        assert captured["user_registration"].is_new_wallet is False
        assert captured["current_user"].id == tg_user.id

        # confirm at the DB level: exactly one user row and one wallet row
        async with factory() as new_session:
            users = await UserRepository(new_session).list_all(limit=100)
            wallets = await WalletRepository(new_session).list_all(limit=100)

        assert [u.id for u in users] == [tg_user.id]
        assert [w.user_id for w in wallets] == [tg_user.id]
