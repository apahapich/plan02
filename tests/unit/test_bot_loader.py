"""Unit tests for :mod:`src.bot.loader`.

These tests intentionally do **not** touch the Telegram network: they
verify that :func:`create_bot` and :func:`create_dispatcher` return
well-formed aiogram objects and that the dispatcher's router graph
includes the expected sub-routers. The bot token used here is a
fake placeholder; ``_env_file=None`` keeps the test isolated from the
local ``.env``.

Note on dispatcher lifecycle:
    aiogram :class:`Router` instances are module-level singletons in
    this project (see ``src/bot/handlers/*/__init__.py``). A
    :class:`Router` can only be attached to a single parent, so
    :func:`create_dispatcher` is built to be called **once per
    process**. The tests below therefore share a single dispatcher
    instance through a module-scoped fixture.
"""

from __future__ import annotations

import pytest
from aiogram import Bot, Dispatcher

from src.bot.config import Settings
from src.bot.loader import create_bot, create_dispatcher


def _make_settings() -> Settings:
    """Build a :class:`Settings` instance with the minimum required fields.

    All secret fields receive throwaway values; nothing here is a
    real credential.
    """
    return Settings(  # type: ignore[call-arg]
        _env_file=None,
        tg_bot_token="123456:AAABBBCCC-test",
        postgres_password="testpass",
        redis_password="redispass",
    )


@pytest.fixture(scope="module")
def dispatcher() -> Dispatcher:
    """Build the dispatcher exactly once for the whole test module."""
    return create_dispatcher()


class TestCreateBot:
    def test_returns_bot_instance(self) -> None:
        bot = create_bot(_make_settings())
        assert isinstance(bot, Bot)

    def test_default_parse_mode_is_html(self) -> None:
        bot = create_bot(_make_settings())
        # ``default`` is a ``DefaultBotProperties`` namespace; aiogram
        # exposes the configured ParseMode as the ``parse_mode`` attr.
        assert bot.default is not None
        assert getattr(bot.default, "parse_mode", None) == "HTML"


class TestCreateDispatcher:
    def test_returns_dispatcher_instance(self, dispatcher: Dispatcher) -> None:
        assert isinstance(dispatcher, Dispatcher)

    def test_includes_root_and_handler_routers(self, dispatcher: Dispatcher) -> None:
        # ``chain_tail`` walks the dispatcher's full router tree.
        router_names = {r.name for r in dispatcher.chain_tail}
        assert "root" in router_names
        assert "private" in router_names
        assert "group" in router_names
        assert "admin" in router_names

    def test_has_registered_outer_middlewares_on_update(self, dispatcher: Dispatcher) -> None:
        # ``ThrottleMiddleware`` + ``UserRegisterMiddleware`` are
        # registered as outer middlewares on the update observer.
        # The exact number depends on aiogram internals (it
        # auto-registers ``UserContextMiddleware``), but it must
        # include at least our two.
        outer = list(dispatcher.update.outer_middleware)
        assert len(outer) >= 2
