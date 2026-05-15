"""Alembic environment for async SQLAlchemy.

The real database URL is loaded from :class:`src.bot.config.Settings`
(not from ``alembic.ini``). ``target_metadata`` is bound to
:attr:`src.db.base.Base.metadata`.

Phase 0.4: ``users`` and ``wallets`` are now registered. They are pulled
in by importing :mod:`src.core.models` below, which is the single place
that aggregates every ORM model in the project.

TODO: as new ORM models are added in later phases (``deals``,
``transactions``, ``reputation_entries``, ...), add them to
``src/core/models/__init__.py``. They will be picked up here
automatically without touching this file again.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

import src.core.models  # noqa: F401  # registers User, Wallet in Base.metadata
from src.bot.config import get_settings
from src.db.base import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
config.set_main_option("sqlalchemy.url", settings.database_url)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    Emits SQL to the script output instead of connecting to a real DB.
    Useful for generating SQL for manual review or running in an
    environment that doesn't have direct DB access.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    """Run migrations using an already-opened synchronous-style connection."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Run migrations in 'online' mode using an async engine."""
    connectable = async_engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        future=True,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
