"""Unit tests for :class:`UserRegisterMiddleware`.

The middleware is exercised in isolation: the real
:func:`src.db.session.async_session`, :class:`UserRepository`,
:class:`WalletRepository` and :class:`UserService` are replaced via
``monkeypatch`` with lightweight fakes. The tests focus on the
middleware's *behaviour* (pass-through for bots, session lifecycle,
data injection) rather than the SQLAlchemy plumbing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest

from src.bot.middlewares.user_register import UserRegisterMiddleware

# ---------------------------------------------------------------------------
# Test fakes
# ---------------------------------------------------------------------------


@dataclass
class FakeAiogramUser:
    """Stand-in for :class:`aiogram.types.User` with the fields we read."""

    id: int
    is_bot: bool = False
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language_code: str | None = None
    is_premium: bool = False


class FakeEvent:
    """Stand-in for an aiogram :class:`TelegramObject` (no behaviour needed)."""


@dataclass
class FakeSession:
    """Records commit / rollback / close calls."""

    commits: int = 0
    rollbacks: int = 0
    closes: int = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def close(self) -> None:
        self.closes += 1


class FakeSessionContextManager:
    """Mimics :func:`async_session` as a no-op async context manager."""

    def __init__(self, session: FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> FakeSession:
        return self._session

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: object,
    ) -> bool:
        # Mirror the production helper: rollback on exception, always close.
        if exc_type is not None:
            await self._session.rollback()
        await self._session.close()
        return False


@dataclass
class FakeUser:
    """Stand-in for :class:`src.core.models.User`."""

    id: int


@dataclass
class FakeWallet:
    """Stand-in for :class:`src.core.models.Wallet`."""

    user_id: int


@dataclass
class FakeRegistrationResult:
    """Stand-in for :class:`UserRegistrationResult`."""

    user: FakeUser
    wallet: FakeWallet
    is_new_user: bool = True
    is_new_wallet: bool = True


@dataclass
class FakeUserService:
    """Records calls to :meth:`register_or_update_user`."""

    calls: list[Any] = field(default_factory=list)

    async def register_or_update_user(self, payload: Any) -> FakeRegistrationResult:
        self.calls.append(payload)
        return FakeRegistrationResult(
            user=FakeUser(id=payload.user_id),
            wallet=FakeWallet(user_id=payload.user_id),
        )


# ---------------------------------------------------------------------------
# Fixture wiring
# ---------------------------------------------------------------------------


@dataclass
class MiddlewareHarness:
    """Bundle of objects the tests need to introspect."""

    middleware: UserRegisterMiddleware
    session: FakeSession
    service_instances: list[FakeUserService]


@pytest.fixture
def harness(monkeypatch: pytest.MonkeyPatch) -> MiddlewareHarness:
    """Patch the middleware's module-level dependencies with fakes."""
    fake_session = FakeSession()
    service_instances: list[FakeUserService] = []

    def fake_async_session() -> FakeSessionContextManager:
        return FakeSessionContextManager(fake_session)

    def fake_user_service(*, user_repo: Any, wallet_repo: Any) -> FakeUserService:
        instance = FakeUserService()
        service_instances.append(instance)
        return instance

    monkeypatch.setattr(
        "src.bot.middlewares.user_register.async_session",
        fake_async_session,
    )
    monkeypatch.setattr(
        "src.bot.middlewares.user_register.UserRepository",
        lambda session: ("fake-user-repo", session),
    )
    monkeypatch.setattr(
        "src.bot.middlewares.user_register.WalletRepository",
        lambda session: ("fake-wallet-repo", session),
    )
    monkeypatch.setattr(
        "src.bot.middlewares.user_register.UserService",
        fake_user_service,
    )

    return MiddlewareHarness(
        middleware=UserRegisterMiddleware(),
        session=fake_session,
        service_instances=service_instances,
    )


# ---------------------------------------------------------------------------
# Pass-through cases
# ---------------------------------------------------------------------------


class TestPassThrough:
    async def test_no_event_from_user_skips_registration(self, harness: MiddlewareHarness) -> None:
        captured: dict[str, Any] = {}

        async def handler(event: Any, data: dict[str, Any]) -> str:
            captured["data"] = dict(data)
            return "ok"

        result = await harness.middleware(handler, FakeEvent(), {})

        assert result == "ok"
        assert harness.session.commits == 0
        assert harness.session.rollbacks == 0
        assert harness.session.closes == 0
        assert harness.service_instances == []
        assert "current_user" not in captured["data"]
        assert "db_session" not in captured["data"]

    async def test_bot_user_skips_registration(self, harness: MiddlewareHarness) -> None:
        bot_user = FakeAiogramUser(id=12345, is_bot=True, username="otherbot")
        captured: dict[str, Any] = {}

        async def handler(event: Any, data: dict[str, Any]) -> str:
            captured["data"] = dict(data)
            return "ok"

        result = await harness.middleware(handler, FakeEvent(), {"event_from_user": bot_user})

        assert result == "ok"
        assert harness.session.commits == 0
        assert harness.session.rollbacks == 0
        assert harness.service_instances == []
        assert "current_user" not in captured["data"]


# ---------------------------------------------------------------------------
# Real-user happy path
# ---------------------------------------------------------------------------


class TestRegisterRealUser:
    async def test_calls_service_and_injects_context(self, harness: MiddlewareHarness) -> None:
        user = FakeAiogramUser(
            id=1001,
            username="alice",
            first_name="Alice",
            last_name="Anderson",
            language_code="en",
            is_premium=True,
        )
        captured: dict[str, Any] = {}

        async def handler(event: Any, data: dict[str, Any]) -> str:
            captured.update(data)
            return "ok"

        result = await harness.middleware(handler, FakeEvent(), {"event_from_user": user})

        assert result == "ok"
        # The service was constructed and called exactly once.
        assert len(harness.service_instances) == 1
        service = harness.service_instances[0]
        assert len(service.calls) == 1
        payload = service.calls[0]
        assert payload.user_id == 1001
        assert payload.username == "alice"
        assert payload.first_name == "Alice"
        assert payload.last_name == "Anderson"
        assert payload.language_code == "en"
        assert payload.is_premium is True
        assert payload.referrer_id is None

        # Handler data was populated with the registration outcome.
        assert isinstance(captured["current_user"], FakeUser)
        assert captured["current_user"].id == 1001
        assert isinstance(captured["current_wallet"], FakeWallet)
        assert captured["current_wallet"].user_id == 1001
        assert isinstance(captured["user_registration"], FakeRegistrationResult)
        assert "db_session" in captured
        assert captured["user_service"] is service

    async def test_commits_on_success_and_closes_session(self, harness: MiddlewareHarness) -> None:
        user = FakeAiogramUser(id=42, username="bob")

        async def handler(event: Any, data: dict[str, Any]) -> str:
            return "done"

        result = await harness.middleware(handler, FakeEvent(), {"event_from_user": user})

        assert result == "done"
        assert harness.session.commits == 1
        assert harness.session.rollbacks == 0
        assert harness.session.closes == 1

    async def test_handles_missing_optional_telegram_fields(
        self, harness: MiddlewareHarness
    ) -> None:
        # Minimal user: only id and is_bot=False; everything else is None.
        user = FakeAiogramUser(id=7)

        async def handler(event: Any, data: dict[str, Any]) -> str:
            return "ok"

        result = await harness.middleware(handler, FakeEvent(), {"event_from_user": user})

        assert result == "ok"
        payload = harness.service_instances[0].calls[0]
        assert payload.user_id == 7
        assert payload.username is None
        assert payload.first_name is None
        assert payload.is_premium is False


# ---------------------------------------------------------------------------
# Error path
# ---------------------------------------------------------------------------


class TestRollbackOnError:
    async def test_handler_exception_triggers_rollback(self, harness: MiddlewareHarness) -> None:
        user = FakeAiogramUser(id=99, username="eve")

        async def boom(event: Any, data: dict[str, Any]) -> str:
            raise RuntimeError("handler exploded")

        with pytest.raises(RuntimeError, match="handler exploded"):
            await harness.middleware(boom, FakeEvent(), {"event_from_user": user})

        # No commit on the error path.
        assert harness.session.commits == 0
        # The middleware calls rollback explicitly; the context manager
        # also calls it on its way out. Either way it must happen at
        # least once.
        assert harness.session.rollbacks >= 1
        # The session must still be closed.
        assert harness.session.closes == 1
        # The service was constructed and called before the handler raised.
        assert len(harness.service_instances) == 1
        assert len(harness.service_instances[0].calls) == 1

    async def test_service_exception_triggers_rollback_and_skips_handler(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If ``register_or_update_user`` raises, no handler runs and the
        session is rolled back / closed cleanly.

        This guards the contract that any failure during user
        registration (DB outage, integrity error, validation error, ...)
        propagates out of the middleware without ever leaking commits
        or invoking downstream handlers.
        """
        fake_session = FakeSession()

        def fake_async_session() -> FakeSessionContextManager:
            return FakeSessionContextManager(fake_session)

        class FailingUserService:
            """Always blows up on registration."""

            async def register_or_update_user(self, payload: Any) -> Any:
                raise RuntimeError("registration failed")

        constructed: list[FailingUserService] = []

        def failing_user_service(*, user_repo: Any, wallet_repo: Any) -> FailingUserService:
            instance = FailingUserService()
            constructed.append(instance)
            return instance

        monkeypatch.setattr(
            "src.bot.middlewares.user_register.async_session",
            fake_async_session,
        )
        monkeypatch.setattr(
            "src.bot.middlewares.user_register.UserRepository",
            lambda session: ("fake-user-repo", session),
        )
        monkeypatch.setattr(
            "src.bot.middlewares.user_register.WalletRepository",
            lambda session: ("fake-wallet-repo", session),
        )
        monkeypatch.setattr(
            "src.bot.middlewares.user_register.UserService",
            failing_user_service,
        )

        middleware = UserRegisterMiddleware()
        user = FakeAiogramUser(id=777, username="kaboom")

        handler_calls: list[Any] = []

        async def handler(event: Any, data: dict[str, Any]) -> str:
            handler_calls.append((event, data))
            return "should-not-run"

        with pytest.raises(RuntimeError, match="registration failed"):
            await middleware(handler, FakeEvent(), {"event_from_user": user})

        # Handler must never execute when registration fails.
        assert handler_calls == []
        # Service was constructed once and we know it raised.
        assert len(constructed) == 1
        # No commit; rollback at least once (via async_session's __aexit__);
        # session is always closed.
        assert fake_session.commits == 0
        assert fake_session.rollbacks >= 1
        assert fake_session.closes == 1
