"""Async SQLAlchemy engine and session helpers.

This module is intentionally minimal: it only provides the plumbing for
building an async engine and a session factory based on the application
:class:`~src.bot.config.Settings`. It does **not** open any connections
at import time — the engine and session factory are constructed lazily
on first use via :func:`get_engine` / :func:`get_session_factory`.

Usage::

    from src.db.session import async_session

    async with async_session() as session:
        # ... use session ...
        await session.execute(...)

The :func:`async_session` context manager opens a session, yields it,
issues a ``rollback`` on any exception, and always closes the session.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import TYPE_CHECKING

from loguru import logger
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from src.bot.config import get_settings

if TYPE_CHECKING:
    from src.bot.config import Settings


def create_engine(settings: "Settings") -> AsyncEngine:
    """Create a new async engine from the given settings.

    Args:
        settings: Application settings instance providing ``database_url``.

    Returns:
        A fresh :class:`AsyncEngine`. Caller is responsible for disposing
        of it when no longer needed (usually only relevant in tests).
    """
    logger.debug("Creating async SQLAlchemy engine")
    return create_async_engine(
        settings.database_url,
        echo=False,
        future=True,
        pool_pre_ping=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    """Create a session factory bound to the given engine.

    Args:
        engine: An :class:`AsyncEngine` to bind sessions to.

    Returns:
        A configured :class:`async_sessionmaker`. Sessions produced by
        the factory do not expire attributes on commit, which matches
        the typical pattern for async services.
    """
    return async_sessionmaker(
        bind=engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )


@lru_cache(maxsize=1)
def get_engine() -> AsyncEngine:
    """Return a process-wide cached async engine.

    The engine is built from :func:`get_settings` on first call.
    """
    settings = get_settings()
    return create_engine(settings)


@lru_cache(maxsize=1)
def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return a process-wide cached session factory bound to :func:`get_engine`."""
    return create_session_factory(get_engine())


@asynccontextmanager
async def async_session() -> AsyncIterator[AsyncSession]:
    """Async context manager that yields a session and handles cleanup.

    Behavior:
        * Opens a new session from :func:`get_session_factory`.
        * Yields the session to the caller.
        * On any exception, issues ``rollback`` before re-raising.
        * Always closes the session in the ``finally`` block.

    Note:
        This helper does **not** commit. Commits are the caller's
        responsibility (typically a service or repository).
    """
    factory = get_session_factory()
    session = factory()
    try:
        yield session
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()
