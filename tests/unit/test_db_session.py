"""Unit tests for src/db/session.py."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from src.db import session as session_module
from src.db.session import (
    async_session,
    create_engine,
    create_session_factory,
)


def _fake_settings(url: str = "sqlite+aiosqlite:///:memory:") -> SimpleNamespace:
    """Return a minimal stand-in for Settings with only ``database_url``.

    The real :class:`Settings` exposes ``database_url`` as a computed
    property; for tests we only need an object with that attribute.
    """
    return SimpleNamespace(database_url=url)


class TestCreateEngine:
    def test_returns_async_engine(self) -> None:
        engine = create_engine(_fake_settings())  # type: ignore[arg-type]
        try:
            assert isinstance(engine, AsyncEngine)
        finally:
            engine.sync_engine.dispose()

    def test_uses_provided_url(self) -> None:
        engine = create_engine(_fake_settings("sqlite+aiosqlite:///:memory:"))  # type: ignore[arg-type]
        try:
            assert engine.url.drivername == "sqlite+aiosqlite"
        finally:
            engine.sync_engine.dispose()


class TestCreateSessionFactory:
    def test_returns_session_factory(self) -> None:
        engine = create_engine(_fake_settings())  # type: ignore[arg-type]
        try:
            factory = create_session_factory(engine)
            assert isinstance(factory, async_sessionmaker)
        finally:
            engine.sync_engine.dispose()

    def test_factory_produces_async_session(self) -> None:
        engine = create_engine(_fake_settings())  # type: ignore[arg-type]
        try:
            factory = create_session_factory(engine)
            session = factory()
            try:
                assert isinstance(session, AsyncSession)
                assert session.sync_session.expire_on_commit is False
            finally:
                pass
        finally:
            engine.sync_engine.dispose()


class TestAsyncSessionContextManager:
    async def test_rollback_called_on_exception(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_session = AsyncMock()
        factory = MagicMock(return_value=mock_session)
        monkeypatch.setattr(session_module, "get_session_factory", lambda: factory)

        with pytest.raises(RuntimeError, match="boom"):
            async with async_session() as session:
                assert session is mock_session
                raise RuntimeError("boom")

        mock_session.rollback.assert_awaited_once()
        mock_session.close.assert_awaited_once()
        mock_session.commit.assert_not_called()

    async def test_no_rollback_on_normal_exit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_session = AsyncMock()
        factory = MagicMock(return_value=mock_session)
        monkeypatch.setattr(session_module, "get_session_factory", lambda: factory)

        async with async_session() as session:
            assert session is mock_session

        mock_session.rollback.assert_not_called()
        mock_session.close.assert_awaited_once()

    async def test_close_called_even_if_rollback_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        mock_session = AsyncMock()
        mock_session.rollback.side_effect = RuntimeError("rollback failed")
        factory = MagicMock(return_value=mock_session)
        monkeypatch.setattr(session_module, "get_session_factory", lambda: factory)

        with pytest.raises(RuntimeError):
            async with async_session():
                raise ValueError("original")

        mock_session.close.assert_awaited_once()
