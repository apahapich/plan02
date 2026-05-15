"""Unit tests for :func:`~src.bot.handlers.private.start.handle_start`.

Uses a lightweight fake ``Message`` so the tests run without a live bot
or database connection.  The middleware layer is bypassed intentionally -
these are unit tests for the handler function in isolation.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

from src.bot.handlers.private.start import handle_start
from src.bot.texts import QUICK_MENU_TITLE, START_WELCOME

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_fake_message(user_id: int = 123456789) -> MagicMock:
    """Return a fake :class:`~aiogram.types.Message` with an async ``answer``."""
    message = MagicMock()
    message.answer = AsyncMock()
    from_user = MagicMock()
    from_user.id = user_id
    message.from_user = from_user
    return message


def _make_fake_user(user_id: int = 123456789) -> MagicMock:
    """Return a fake ORM :class:`~src.core.models.User`."""
    user = MagicMock()
    user.id = user_id
    return user


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestHandleStart:
    async def test_answer_called_once(self) -> None:
        message = _make_fake_message()
        await handle_start(message)
        message.answer.assert_awaited_once()

    async def test_answer_contains_welcome_text(self) -> None:
        message = _make_fake_message(user_id=42)
        await handle_start(message)

        call_kwargs: dict[str, Any] = message.answer.call_args.kwargs
        text: str = call_kwargs["text"]
        assert START_WELCOME.format(user_id=42)[:20] in text

    async def test_answer_contains_quick_menu_title(self) -> None:
        message = _make_fake_message(user_id=42)
        await handle_start(message)

        call_kwargs: dict[str, Any] = message.answer.call_args.kwargs
        assert QUICK_MENU_TITLE in call_kwargs["text"]

    async def test_reply_markup_is_passed(self) -> None:
        message = _make_fake_message()
        await handle_start(message)

        call_kwargs: dict[str, Any] = message.answer.call_args.kwargs
        assert call_kwargs.get("reply_markup") is not None

    async def test_no_crash_when_current_user_is_none(self) -> None:
        message = _make_fake_message(user_id=99)
        await handle_start(message, current_user=None)
        message.answer.assert_awaited_once()

    async def test_uses_current_user_id_when_provided(self) -> None:
        message = _make_fake_message(user_id=111)
        user = _make_fake_user(user_id=999)

        await handle_start(message, current_user=user)

        call_kwargs: dict[str, Any] = message.answer.call_args.kwargs
        assert "999" in call_kwargs["text"]

    async def test_falls_back_to_from_user_id_when_no_current_user(self) -> None:
        message = _make_fake_message(user_id=777)
        await handle_start(message, current_user=None)

        call_kwargs: dict[str, Any] = message.answer.call_args.kwargs
        assert "777" in call_kwargs["text"]

    async def test_no_crash_when_from_user_is_none(self) -> None:
        message = _make_fake_message()
        message.from_user = None

        await handle_start(message, current_user=None)

        message.answer.assert_awaited_once()
        call_kwargs: dict[str, Any] = message.answer.call_args.kwargs
        assert "unknown" in call_kwargs["text"]
