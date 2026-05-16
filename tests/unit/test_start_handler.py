"""Unit tests for :mod:`src.bot.handlers.private.start`.

The tests exercise both ``/start`` flavours:

* :func:`handle_start` -- plain ``/start`` greeting (no payload).
* :func:`handle_start_deal` -- ``/start deal_<token>`` deeplink that
  accepts the deal on behalf of the partner.

A lightweight fake ``Message`` (and a ``SimpleNamespace``-style
``CommandObject``) keeps the tests free of a live bot or database
connection. The middleware layer is bypassed intentionally - these
are unit tests for the handler functions in isolation.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from src.bot.handlers.private import start as start_module
from src.bot.handlers.private.start import handle_start, handle_start_deal
from src.bot.texts import (
    DEAL_ACCEPT_ERROR_GENERIC,
    DEAL_ACCEPT_ERROR_NOT_FOUND,
    DEAL_ACCEPT_ERROR_UNAVAILABLE,
    DEAL_ACCEPTED,
    QUICK_MENU_TITLE,
    START_WELCOME,
)
from src.core.exceptions import (
    DealAcceptanceError,
    DealNotFoundError,
    DealValidationError,
)
from src.core.models import DealCreatorRole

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


def _make_command(args: str | None) -> SimpleNamespace:
    """Return a stand-in for :class:`aiogram.filters.CommandObject`.

    Only the ``args`` attribute is read by the handler under test, so a
    plain :class:`SimpleNamespace` is enough.
    """
    return SimpleNamespace(args=args)


def _make_fake_db_session() -> MagicMock:
    """Return a fake ``AsyncSession`` whose ``commit`` is awaitable.

    Tests can both ``await`` ``commit`` (as the handler does) and
    assert call counts / inject side effects to simulate database
    failures.
    """
    session = MagicMock(name="db_session")
    session.commit = AsyncMock()
    return session


_DEFAULT_DEAL_ID = UUID("11111111-2222-3333-4444-555555555555")
"""Module-level default ``deal_id`` for :func:`_make_accept_result`.

Hoisted out of the function default to keep ruff B008 happy: function
defaults are evaluated once at definition time, but extracting the
literal makes intent explicit and lets individual tests override it
via the keyword argument.
"""


def _make_accept_result(
    *,
    deal_id: UUID | str = _DEFAULT_DEAL_ID,
    creator_role: DealCreatorRole = DealCreatorRole.BUYER,
    amount: str = "100.00000000",
    terms: str = "Buyer pays 100 USDT, seller delivers within 24h. Standard agreement.",
) -> SimpleNamespace:
    """Build a stand-in :class:`AcceptDealResult` with a fake deal."""
    deal = SimpleNamespace(
        id=deal_id,
        creator_role=creator_role,
        amount_usdt=Decimal(amount),
        terms=terms,
    )
    event = SimpleNamespace(event_type="partner_joined")
    return SimpleNamespace(deal=deal, event=event)


class _StubDealService:
    """Test double for :class:`DealService` with only ``accept_deeplink``.

    Tests pre-load ``accept_deeplink.return_value`` (or set
    ``side_effect``) before invoking the handler, then assert the call
    arguments match what the handler passed in.
    """

    def __init__(self) -> None:
        self.accept_deeplink = AsyncMock()


@pytest.fixture()
def stub_service(monkeypatch: pytest.MonkeyPatch) -> _StubDealService:
    """Replace ``_build_deal_service`` with a stub for the duration of a test."""
    stub = _StubDealService()
    monkeypatch.setattr(
        start_module,
        "_build_deal_service",
        lambda _db_session: stub,
    )
    return stub


# ---------------------------------------------------------------------------
# Plain /start (no payload) -- regression coverage from the original suite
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


# ---------------------------------------------------------------------------
# /start deal_<token> deeplink handler
# ---------------------------------------------------------------------------


class TestHandleStartDealFallback:
    """Payload routing rules of :func:`handle_start_deal`."""

    async def test_empty_payload_falls_back_to_plain_start(
        self,
        stub_service: _StubDealService,
    ) -> None:
        message = _make_fake_message(user_id=42)
        command = _make_command(args=None)

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=999),
            db_session=_make_fake_db_session(),
        )

        message.answer.assert_awaited_once()
        kwargs = message.answer.call_args.kwargs
        assert START_WELCOME.format(user_id=999)[:20] in kwargs["text"]
        assert kwargs.get("reply_markup") is not None
        stub_service.accept_deeplink.assert_not_awaited()

    async def test_blank_args_falls_back_to_plain_start(
        self,
        stub_service: _StubDealService,
    ) -> None:
        message = _make_fake_message(user_id=11)
        command = _make_command(args="")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=11),
            db_session=_make_fake_db_session(),
        )

        kwargs = message.answer.call_args.kwargs
        assert QUICK_MENU_TITLE in kwargs["text"]
        stub_service.accept_deeplink.assert_not_awaited()

    async def test_non_deal_prefix_falls_back_to_plain_start(
        self,
        stub_service: _StubDealService,
    ) -> None:
        message = _make_fake_message(user_id=55)
        command = _make_command(args="ref_abcd1234")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=55),
            db_session=_make_fake_db_session(),
        )

        kwargs = message.answer.call_args.kwargs
        assert QUICK_MENU_TITLE in kwargs["text"]
        stub_service.accept_deeplink.assert_not_awaited()


class TestHandleStartDealMissingDependencies:
    """Generic-error branches when the middleware did not inject context."""

    async def test_missing_current_user_answers_generic(
        self,
        stub_service: _StubDealService,
    ) -> None:
        message = _make_fake_message()
        command = _make_command(args="deal_token123")

        await handle_start_deal(
            message,
            command=command,
            current_user=None,
            db_session=_make_fake_db_session(),
        )

        message.answer.assert_awaited_once_with(text=DEAL_ACCEPT_ERROR_GENERIC)
        stub_service.accept_deeplink.assert_not_awaited()

    async def test_missing_db_session_answers_generic(
        self,
        stub_service: _StubDealService,
    ) -> None:
        message = _make_fake_message()
        command = _make_command(args="deal_token123")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=10),
            db_session=None,
        )

        message.answer.assert_awaited_once_with(text=DEAL_ACCEPT_ERROR_GENERIC)
        stub_service.accept_deeplink.assert_not_awaited()


class TestHandleStartDealHappyPath:
    """Successful acceptance flow."""

    async def test_calls_service_with_token_and_partner_id(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.return_value = _make_accept_result()
        message = _make_fake_message()
        command = _make_command(args="deal_my-secret-token")
        db_session = _make_fake_db_session()

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=4242),
            db_session=db_session,
        )

        stub_service.accept_deeplink.assert_awaited_once_with(
            "my-secret-token", 4242
        )

    async def test_strips_only_the_deal_prefix(
        self,
        stub_service: _StubDealService,
    ) -> None:
        """Only the leading ``deal_`` is stripped; the rest is passed verbatim."""
        stub_service.accept_deeplink.return_value = _make_accept_result()
        message = _make_fake_message()
        # Payload contains another ``deal_`` substring inside the token.
        command = _make_command(args="deal_inner_deal_value")
        db_session = _make_fake_db_session()

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=1),
            db_session=db_session,
        )

        stub_service.accept_deeplink.assert_awaited_once_with(
            "inner_deal_value", 1
        )

    async def test_commits_before_answering(
        self,
        stub_service: _StubDealService,
    ) -> None:
        """``db_session.commit`` must fire *before* the reply.

        Mirrors the contract from :func:`handle_deal_confirm`: if the
        partner sees :data:`DEAL_ACCEPTED`, the deal must already be
        durably accepted in the database.
        """
        stub_service.accept_deeplink.return_value = _make_accept_result()
        message = _make_fake_message()
        command = _make_command(args="deal_token-xyz")
        db_session = _make_fake_db_session()

        call_order: list[str] = []
        db_session.commit.side_effect = lambda: call_order.append("commit")
        message.answer.side_effect = lambda *_a, **_kw: call_order.append("answer")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=42),
            db_session=db_session,
        )

        assert call_order == ["commit", "answer"]

    async def test_sends_deal_accepted_text(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.return_value = _make_accept_result(
            deal_id=UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
            creator_role=DealCreatorRole.BUYER,
            amount="50.00000000",
            terms="Standard plain-text terms agreed by both parties.",
        )
        message = _make_fake_message()
        command = _make_command(args="deal_some-token")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=42),
            db_session=_make_fake_db_session(),
        )

        message.answer.assert_awaited_once()
        kwargs = message.answer.call_args.kwargs
        text = kwargs["text"]
        assert "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee" in text
        assert "50.00000000" in text
        # Sanity-check: it is the DEAL_ACCEPTED template that was used,
        # not one of the error templates.
        assert DEAL_ACCEPTED.split("{", 1)[0] in text

    async def test_partner_role_is_seller_when_creator_is_buyer(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.return_value = _make_accept_result(
            creator_role=DealCreatorRole.BUYER,
        )
        message = _make_fake_message()
        command = _make_command(args="deal_t")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=10),
            db_session=_make_fake_db_session(),
        )

        text: str = message.answer.call_args.kwargs["text"]
        # "Prodavets" (Russian for "seller") -- partner role.
        assert "\u041f\u0440\u043e\u0434\u0430\u0432\u0435\u0446" in text
        # "Pokupatel" (Russian for "buyer") -- creator role.
        assert "\u041f\u043e\u043a\u0443\u043f\u0430\u0442\u0435\u043b\u044c" in text

    async def test_partner_role_is_buyer_when_creator_is_seller(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.return_value = _make_accept_result(
            creator_role=DealCreatorRole.SELLER,
        )
        message = _make_fake_message()
        command = _make_command(args="deal_t")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=10),
            db_session=_make_fake_db_session(),
        )

        text: str = message.answer.call_args.kwargs["text"]
        # "Pokupatel" (buyer) is the partner; "Prodavets" (seller) is creator.
        assert "\u041f\u043e\u043a\u0443\u043f\u0430\u0442\u0435\u043b\u044c" in text
        assert "\u041f\u0440\u043e\u0434\u0430\u0432\u0435\u0446" in text

    async def test_terms_are_html_escaped(
        self,
        stub_service: _StubDealService,
    ) -> None:
        # Raw HTML in the terms must be escaped before reaching the user.
        raw_terms = "Some <b>html-like</b> & dangerous <terms> agreed by parties."
        stub_service.accept_deeplink.return_value = _make_accept_result(
            terms=raw_terms,
        )
        message = _make_fake_message()
        command = _make_command(args="deal_t")

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=42),
            db_session=_make_fake_db_session(),
        )

        text: str = message.answer.call_args.kwargs["text"]
        assert "<b>html-like</b>" not in text
        assert "&lt;b&gt;html-like&lt;/b&gt;" in text
        assert "&amp;" in text
        assert "&lt;terms&gt;" in text


class TestHandleStartDealCommitFailure:
    """Behaviour when the explicit ``commit`` raises."""

    async def test_commit_failure_propagates(
        self,
        stub_service: _StubDealService,
    ) -> None:
        """If ``commit`` raises, the exception bubbles up so the
        middleware can roll the session back. The acceptance reply
        must NOT be sent.
        """
        stub_service.accept_deeplink.return_value = _make_accept_result()
        message = _make_fake_message()
        command = _make_command(args="deal_t")
        db_session = _make_fake_db_session()
        db_session.commit.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError, match="db down"):
            await handle_start_deal(
                message,
                command=command,
                current_user=_make_fake_user(user_id=42),
                db_session=db_session,
            )

        # No DEAL_ACCEPTED reply was sent.
        message.answer.assert_not_awaited()


class TestHandleStartDealDomainErrors:
    """Domain-exception -> user-facing string mapping."""

    async def test_deal_not_found_answers_not_found(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.side_effect = DealNotFoundError("nope")
        message = _make_fake_message()
        command = _make_command(args="deal_unknown")
        db_session = _make_fake_db_session()

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=42),
            db_session=db_session,
        )

        message.answer.assert_awaited_once_with(text=DEAL_ACCEPT_ERROR_NOT_FOUND)
        db_session.commit.assert_not_awaited()

    async def test_deal_acceptance_error_answers_unavailable(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.side_effect = DealAcceptanceError("expired")
        message = _make_fake_message()
        command = _make_command(args="deal_token")
        db_session = _make_fake_db_session()

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=42),
            db_session=db_session,
        )

        message.answer.assert_awaited_once_with(
            text=DEAL_ACCEPT_ERROR_UNAVAILABLE
        )
        db_session.commit.assert_not_awaited()

    async def test_deal_validation_error_answers_unavailable(
        self,
        stub_service: _StubDealService,
    ) -> None:
        stub_service.accept_deeplink.side_effect = DealValidationError("bad token")
        message = _make_fake_message()
        command = _make_command(args="deal_")  # token after prefix is empty
        db_session = _make_fake_db_session()

        await handle_start_deal(
            message,
            command=command,
            current_user=_make_fake_user(user_id=42),
            db_session=db_session,
        )

        message.answer.assert_awaited_once_with(
            text=DEAL_ACCEPT_ERROR_UNAVAILABLE
        )
        db_session.commit.assert_not_awaited()
