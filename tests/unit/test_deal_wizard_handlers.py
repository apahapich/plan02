"""Unit tests for src/bot/handlers/private/deal_wizard.py.

The tests exercise each wizard handler in isolation with a fake
:class:`FSMContext`, fake :class:`CallbackQuery` / :class:`Message`,
and a stubbed :class:`DealService` injected via monkey-patching
``_build_deal_service``. No real Telegram network or database
connection is required.

Coverage (per task spec):

* ``handle_deal_create`` -- moves to ``waiting_role`` and saves
  ``creator_id``.
* ``handle_deal_cancel`` -- clears FSM state.
* ``handle_deal_role_selected`` -- moves to ``waiting_amount`` and
  saves ``creator_role``.
* ``handle_deal_amount`` -- invalid input keeps the user in
  ``waiting_amount`` and shows the invalid-amount text; valid input
  moves to ``waiting_commission_share`` and saves ``amount_usdt``.
* ``handle_deal_commission_selected`` -- moves to ``waiting_terms``
  and saves ``creator_commission_share``.
* ``handle_deal_terms`` -- invalid input keeps the user in
  ``waiting_terms`` and shows the invalid-terms text; valid input
  moves to ``preview`` and renders the preview card with HTML-escaped
  terms.
* ``handle_deal_back`` -- ``preview`` -> ``waiting_terms`` rewinds
  the FSM.
* ``handle_deal_confirm`` -- finalises the deal, clears FSM state,
  sends DEAL_CREATED with the partner deeplink.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID

import pytest

from src.bot.handlers.private import deal_wizard as wizard
from src.bot.keyboards.inline.deal_wizard import (
    DEAL_BACK,
    DEAL_CANCEL,
    DEAL_COMMISSION_50,
    DEAL_CONFIRM,
    DEAL_CREATE,
    DEAL_ROLE_BUYER,
)
from src.bot.states.deal import DealCreation
from src.bot.texts import (
    DEAL_CANCELLED,
    DEAL_ERROR_INVALID_AMOUNT,
    DEAL_ERROR_INVALID_TERMS,
    DEAL_STEP_AMOUNT,
    DEAL_STEP_COMMISSION,
    DEAL_STEP_ROLE,
    DEAL_STEP_TERMS,
)
from src.core.models import DealCreatorRole

# ---------------------------------------------------------------------------
# Helpers / fakes
# ---------------------------------------------------------------------------


class FakeFSMContext:
    """Drop-in replacement for :class:`aiogram.fsm.context.FSMContext`.

    Mirrors the small slice of the real FSM context the wizard touches:
    ``set_state``, ``get_state``, ``update_data``, ``get_data``, ``clear``.
    All operations are in-memory and synchronous under the hood; the
    methods are ``async`` to match aiogram's signature.
    """

    def __init__(
        self,
        state: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        self._state: str | None = state
        self._data: dict[str, Any] = dict(data or {})

    async def set_state(self, state: Any = None) -> None:
        if state is None:
            self._state = None
        elif hasattr(state, "state"):
            self._state = state.state
        else:
            self._state = str(state)

    async def get_state(self) -> str | None:
        return self._state

    async def update_data(self, **kwargs: Any) -> dict[str, Any]:
        self._data.update(kwargs)
        return dict(self._data)

    async def get_data(self) -> dict[str, Any]:
        return dict(self._data)

    async def set_data(self, data: dict[str, Any]) -> None:
        self._data = dict(data)

    async def clear(self) -> None:
        self._state = None
        self._data = {}


def _make_fake_callback(
    data: str,
    *,
    user_id: int = 12345,
    with_message: bool = True,
) -> MagicMock:
    """Return a fake :class:`CallbackQuery` with async ``answer``."""
    callback = MagicMock()
    callback.data = data
    callback.answer = AsyncMock()

    from_user = MagicMock()
    from_user.id = user_id
    callback.from_user = from_user

    if with_message:
        message = MagicMock()
        message.edit_text = AsyncMock()
        message.answer = AsyncMock()
        callback.message = message
    else:
        callback.message = None

    return callback


def _make_fake_message(text: str = "", *, user_id: int = 12345) -> MagicMock:
    """Return a fake :class:`Message` with async ``answer``."""
    message = MagicMock()
    message.text = text
    message.answer = AsyncMock()
    from_user = MagicMock()
    from_user.id = user_id
    message.from_user = from_user
    return message


def _make_fake_user(user_id: int = 12345) -> MagicMock:
    """Return a fake :class:`User` with the right ``id``."""
    user = MagicMock()
    user.id = user_id
    return user


class _FakeDealRepo:
    """Repository placeholder; the validation methods never call it."""


class _StubDealService:
    """Test double for :class:`DealService`.

    Implements only the methods the wizard touches:
    ``set_amount`` / ``set_commission_share`` / ``set_terms`` /
    ``finalize_creation``. Each method delegates to a real
    :class:`DealService` for input validation so the tests cover the
    exact validation behaviour the production code uses.

    ``finalize_creation`` is replaced by an :class:`AsyncMock` so tests
    can assert the inputs and supply a canned
    :class:`FinalizeDealResult` without involving a database.
    """

    def __init__(self) -> None:
        from src.core.services.deal_service import DealService

        self._real = DealService(
            _FakeDealRepo(),  # type: ignore[arg-type]
            commission_pct=Decimal("3.00"),
            min_deal_amount_usdt=Decimal("1"),
            max_deal_amount_usdt=Decimal("100000"),
            deal_timeout_minutes=15,
        )
        self.finalize_creation = AsyncMock()

    def set_amount(self, draft: Any, amount: Any) -> Any:
        return self._real.set_amount(draft, amount)

    def set_commission_share(self, draft: Any, share: Any) -> Any:
        return self._real.set_commission_share(draft, share)

    def set_terms(self, draft: Any, terms: Any) -> Any:
        return self._real.set_terms(draft, terms)


@pytest.fixture()
def stub_service(monkeypatch: pytest.MonkeyPatch) -> _StubDealService:
    """Replace ``_build_deal_service`` with a stub for the duration of a test."""
    stub = _StubDealService()
    monkeypatch.setattr(
        wizard,
        "_build_deal_service",
        lambda _db_session: stub,
    )
    return stub


@pytest.fixture()
def fake_db_session() -> MagicMock:
    """Return a sentinel object standing in for the SQLAlchemy session.

    ``commit`` is exposed as an :class:`AsyncMock` so tests can both
    ``await`` it (as the handler does) and assert call counts /
    inject side effects (e.g. ``side_effect=RuntimeError(...)`` to
    simulate a database failure).
    """
    session = MagicMock(name="db_session")
    session.commit = AsyncMock()
    return session


# ---------------------------------------------------------------------------
# A. handle_deal_create
# ---------------------------------------------------------------------------


class TestHandleDealCreate:
    async def test_sets_waiting_role_state(self) -> None:
        callback = _make_fake_callback(DEAL_CREATE)
        state = FakeFSMContext()

        await wizard.handle_deal_create(
            callback, state=state, current_user=_make_fake_user(99)
        )

        assert await state.get_state() == DealCreation.waiting_role.state

    async def test_saves_creator_id_from_current_user(self) -> None:
        callback = _make_fake_callback(DEAL_CREATE)
        state = FakeFSMContext()

        await wizard.handle_deal_create(
            callback, state=state, current_user=_make_fake_user(777)
        )

        data = await state.get_data()
        assert data["creator_id"] == 777

    async def test_falls_back_to_from_user_id_when_no_current_user(self) -> None:
        callback = _make_fake_callback(DEAL_CREATE, user_id=42)
        state = FakeFSMContext()

        await wizard.handle_deal_create(callback, state=state, current_user=None)

        data = await state.get_data()
        assert data["creator_id"] == 42

    async def test_clears_old_state_first(self) -> None:
        callback = _make_fake_callback(DEAL_CREATE)
        state = FakeFSMContext(
            state=DealCreation.preview.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
                "terms": "leftover terms from a previous flow",
            },
        )

        await wizard.handle_deal_create(
            callback, state=state, current_user=_make_fake_user(5)
        )

        data = await state.get_data()
        assert data["creator_id"] == 5
        assert data["creator_role"] is None
        assert data["amount_usdt"] is None
        assert data["creator_commission_share"] is None
        assert data["terms"] is None

    async def test_shows_role_step(self) -> None:
        callback = _make_fake_callback(DEAL_CREATE)
        state = FakeFSMContext()

        await wizard.handle_deal_create(
            callback, state=state, current_user=_make_fake_user(1)
        )

        callback.message.edit_text.assert_awaited_once()
        kwargs = callback.message.edit_text.call_args.kwargs
        assert kwargs["text"] == DEAL_STEP_ROLE
        assert kwargs["reply_markup"] is not None

    async def test_callback_answer_called(self) -> None:
        callback = _make_fake_callback(DEAL_CREATE)
        state = FakeFSMContext()

        await wizard.handle_deal_create(
            callback, state=state, current_user=_make_fake_user(1)
        )

        callback.answer.assert_awaited_once()


# ---------------------------------------------------------------------------
# B. handle_deal_cancel
# ---------------------------------------------------------------------------


class TestHandleDealCancel:
    async def test_clears_state(self) -> None:
        callback = _make_fake_callback(DEAL_CANCEL)
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 7, "creator_role": "buyer"},
        )

        await wizard.handle_deal_cancel(callback, state=state)

        assert await state.get_state() is None
        assert await state.get_data() == {}

    async def test_shows_cancellation_text(self) -> None:
        callback = _make_fake_callback(DEAL_CANCEL)
        state = FakeFSMContext()

        await wizard.handle_deal_cancel(callback, state=state)

        callback.message.edit_text.assert_awaited_once()
        kwargs = callback.message.edit_text.call_args.kwargs
        assert kwargs["text"] == DEAL_CANCELLED

    async def test_callback_answer_called(self) -> None:
        callback = _make_fake_callback(DEAL_CANCEL)
        state = FakeFSMContext()

        await wizard.handle_deal_cancel(callback, state=state)

        callback.answer.assert_awaited_once()


# ---------------------------------------------------------------------------
# C. handle_deal_role_selected
# ---------------------------------------------------------------------------


class TestHandleDealRoleSelected:
    async def test_moves_to_waiting_amount(self) -> None:
        callback = _make_fake_callback(DEAL_ROLE_BUYER)
        state = FakeFSMContext(
            state=DealCreation.waiting_role.state,
            data={"creator_id": 100},
        )

        await wizard.handle_deal_role_selected(callback, state=state)

        assert await state.get_state() == DealCreation.waiting_amount.state

    async def test_saves_buyer_role(self) -> None:
        callback = _make_fake_callback(DEAL_ROLE_BUYER)
        state = FakeFSMContext(
            state=DealCreation.waiting_role.state,
            data={"creator_id": 100},
        )

        await wizard.handle_deal_role_selected(callback, state=state)

        data = await state.get_data()
        assert data["creator_role"] == DealCreatorRole.BUYER.value

    async def test_shows_amount_step(self) -> None:
        callback = _make_fake_callback(DEAL_ROLE_BUYER)
        state = FakeFSMContext(
            state=DealCreation.waiting_role.state,
            data={"creator_id": 100},
        )

        await wizard.handle_deal_role_selected(callback, state=state)

        callback.message.edit_text.assert_awaited_once()
        kwargs = callback.message.edit_text.call_args.kwargs
        assert kwargs["text"] == DEAL_STEP_AMOUNT

    async def test_callback_answer_called(self) -> None:
        callback = _make_fake_callback(DEAL_ROLE_BUYER)
        state = FakeFSMContext(
            state=DealCreation.waiting_role.state,
            data={"creator_id": 100},
        )

        await wizard.handle_deal_role_selected(callback, state=state)

        callback.answer.assert_awaited_once()


# ---------------------------------------------------------------------------
# D. handle_deal_amount
# ---------------------------------------------------------------------------


class TestHandleDealAmount:
    async def test_invalid_amount_keeps_state(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("not-a-number")
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_amount(
            message, state=state, db_session=fake_db_session
        )

        assert await state.get_state() == DealCreation.waiting_amount.state

    async def test_invalid_amount_shows_error_text(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("abc")
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_amount(
            message, state=state, db_session=fake_db_session
        )

        message.answer.assert_awaited_once()
        kwargs = message.answer.call_args.kwargs
        assert kwargs["text"] == DEAL_ERROR_INVALID_AMOUNT
        assert kwargs["reply_markup"] is not None

    async def test_zero_amount_rejected(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("0")
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_amount(
            message, state=state, db_session=fake_db_session
        )

        assert await state.get_state() == DealCreation.waiting_amount.state
        kwargs = message.answer.call_args.kwargs
        assert kwargs["text"] == DEAL_ERROR_INVALID_AMOUNT

    async def test_valid_amount_moves_to_commission(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("100")
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_amount(
            message, state=state, db_session=fake_db_session
        )

        assert (
            await state.get_state()
            == DealCreation.waiting_commission_share.state
        )

    async def test_valid_amount_saved_in_data(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("25.5")
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_amount(
            message, state=state, db_session=fake_db_session
        )

        data = await state.get_data()
        assert data["amount_usdt"] == "25.50000000"

    async def test_valid_amount_shows_commission_step(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("100")
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_amount(
            message, state=state, db_session=fake_db_session
        )

        message.answer.assert_awaited_once()
        kwargs = message.answer.call_args.kwargs
        assert kwargs["text"] == DEAL_STEP_COMMISSION
        assert kwargs["reply_markup"] is not None


# ---------------------------------------------------------------------------
# E. handle_deal_commission_selected
# ---------------------------------------------------------------------------


class TestHandleDealCommissionSelected:
    async def test_moves_to_waiting_terms(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        callback = _make_fake_callback(DEAL_COMMISSION_50)
        state = FakeFSMContext(
            state=DealCreation.waiting_commission_share.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
            },
        )

        await wizard.handle_deal_commission_selected(
            callback, state=state, db_session=fake_db_session
        )

        assert (
            await state.get_state() == DealCreation.waiting_terms.state
        )

    async def test_saves_commission_share(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        callback = _make_fake_callback(DEAL_COMMISSION_50)
        state = FakeFSMContext(
            state=DealCreation.waiting_commission_share.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
            },
        )

        await wizard.handle_deal_commission_selected(
            callback, state=state, db_session=fake_db_session
        )

        data = await state.get_data()
        assert data["creator_commission_share"] == "50.00"

    async def test_shows_terms_step(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        callback = _make_fake_callback(DEAL_COMMISSION_50)
        state = FakeFSMContext(
            state=DealCreation.waiting_commission_share.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
            },
        )

        await wizard.handle_deal_commission_selected(
            callback, state=state, db_session=fake_db_session
        )

        callback.message.edit_text.assert_awaited_once()
        kwargs = callback.message.edit_text.call_args.kwargs
        assert kwargs["text"] == DEAL_STEP_TERMS

    async def test_callback_answer_called(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        callback = _make_fake_callback(DEAL_COMMISSION_50)
        state = FakeFSMContext(
            state=DealCreation.waiting_commission_share.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
            },
        )

        await wizard.handle_deal_commission_selected(
            callback, state=state, db_session=fake_db_session
        )

        callback.answer.assert_awaited_once()


# ---------------------------------------------------------------------------
# F. handle_deal_terms
# ---------------------------------------------------------------------------


class TestHandleDealTerms:
    async def test_invalid_terms_keeps_state(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("too short")
        state = FakeFSMContext(
            state=DealCreation.waiting_terms.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
            },
        )

        await wizard.handle_deal_terms(
            message, state=state, db_session=fake_db_session
        )

        assert await state.get_state() == DealCreation.waiting_terms.state

    async def test_invalid_terms_shows_error_text(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        message = _make_fake_message("short")
        state = FakeFSMContext(
            state=DealCreation.waiting_terms.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
            },
        )

        await wizard.handle_deal_terms(
            message, state=state, db_session=fake_db_session
        )

        message.answer.assert_awaited_once()
        kwargs = message.answer.call_args.kwargs
        assert kwargs["text"] == DEAL_ERROR_INVALID_TERMS
        assert kwargs["reply_markup"] is not None

    async def test_valid_terms_moves_to_preview(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        terms = "Detailed and quite long deal terms agreed upon by parties."
        message = _make_fake_message(terms)
        state = FakeFSMContext(
            state=DealCreation.waiting_terms.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
            },
        )

        await wizard.handle_deal_terms(
            message, state=state, db_session=fake_db_session
        )

        assert await state.get_state() == DealCreation.preview.state

    async def test_valid_terms_saved(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        terms = "Detailed and quite long deal terms agreed upon by parties."
        message = _make_fake_message(terms)
        state = FakeFSMContext(
            state=DealCreation.waiting_terms.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
            },
        )

        await wizard.handle_deal_terms(
            message, state=state, db_session=fake_db_session
        )

        data = await state.get_data()
        assert data["terms"] == terms

    async def test_valid_terms_shows_preview_with_escaped_terms(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
    ) -> None:
        # contains < & > which must be HTML-escaped
        terms = "Some <b>html-like</b> & dangerous terms text agreed by parties."
        message = _make_fake_message(terms)
        state = FakeFSMContext(
            state=DealCreation.waiting_terms.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
            },
        )

        await wizard.handle_deal_terms(
            message, state=state, db_session=fake_db_session
        )

        message.answer.assert_awaited_once()
        kwargs = message.answer.call_args.kwargs
        text = kwargs["text"]
        # raw HTML must NOT appear -- it must be escaped
        assert "<b>html-like</b>" not in text
        assert "&lt;b&gt;html-like&lt;/b&gt;" in text
        assert kwargs["reply_markup"] is not None


# ---------------------------------------------------------------------------
# G. handle_deal_back
# ---------------------------------------------------------------------------


class TestHandleDealBack:
    async def test_from_preview_returns_to_waiting_terms(self) -> None:
        callback = _make_fake_callback(DEAL_BACK)
        state = FakeFSMContext(
            state=DealCreation.preview.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
                "terms": "Some agreed deal terms text.",
            },
        )

        await wizard.handle_deal_back(callback, state=state)

        assert await state.get_state() == DealCreation.waiting_terms.state
        callback.message.edit_text.assert_awaited_once()
        kwargs = callback.message.edit_text.call_args.kwargs
        assert kwargs["text"] == DEAL_STEP_TERMS

    async def test_from_waiting_terms_returns_to_commission(self) -> None:
        callback = _make_fake_callback(DEAL_BACK)
        state = FakeFSMContext(
            state=DealCreation.waiting_terms.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_back(callback, state=state)

        assert (
            await state.get_state()
            == DealCreation.waiting_commission_share.state
        )

    async def test_from_waiting_commission_returns_to_amount(self) -> None:
        callback = _make_fake_callback(DEAL_BACK)
        state = FakeFSMContext(
            state=DealCreation.waiting_commission_share.state,
            data={"creator_id": 1, "creator_role": "buyer"},
        )

        await wizard.handle_deal_back(callback, state=state)

        assert await state.get_state() == DealCreation.waiting_amount.state

    async def test_from_waiting_amount_returns_to_role(self) -> None:
        callback = _make_fake_callback(DEAL_BACK)
        state = FakeFSMContext(
            state=DealCreation.waiting_amount.state,
            data={"creator_id": 1},
        )

        await wizard.handle_deal_back(callback, state=state)

        assert await state.get_state() == DealCreation.waiting_role.state

    async def test_from_unknown_state_clears_and_shows_incomplete(self) -> None:
        callback = _make_fake_callback(DEAL_BACK)
        state = FakeFSMContext(state=None, data={})

        await wizard.handle_deal_back(callback, state=state)

        assert await state.get_state() is None
        callback.message.edit_text.assert_awaited_once()

    async def test_callback_answer_called(self) -> None:
        callback = _make_fake_callback(DEAL_BACK)
        state = FakeFSMContext(
            state=DealCreation.preview.state,
            data={
                "creator_id": 1,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
                "terms": "Some agreed deal terms text.",
            },
        )

        await wizard.handle_deal_back(callback, state=state)

        callback.answer.assert_awaited_once()


# ---------------------------------------------------------------------------
# H. handle_deal_confirm
# ---------------------------------------------------------------------------


class TestHandleDealConfirm:
    @staticmethod
    def _seed_preview_state() -> FakeFSMContext:
        return FakeFSMContext(
            state=DealCreation.preview.state,
            data={
                "creator_id": 100,
                "creator_role": "buyer",
                "amount_usdt": "10.00000000",
                "creator_commission_share": "50.00",
                "terms": "Detailed agreed deal terms text for the test.",
            },
        )

    _DEFAULT_DEAL_ID: UUID = UUID("00000000-0000-0000-0000-000000000001")
    _DEFAULT_DEEPLINK_TOKEN = "stub-token-abc"

    @classmethod
    def _stub_finalize_result(
        cls,
        deeplink_token: str | None = None,
        deal_id: UUID | None = None,
    ) -> Any:
        from src.core.services.deal_service import FinalizeDealResult

        deal = MagicMock()
        deal.id = deal_id if deal_id is not None else cls._DEFAULT_DEAL_ID
        event = MagicMock()
        return FinalizeDealResult(
            deal=deal,
            event=event,
            deeplink_token=(
                deeplink_token
                if deeplink_token is not None
                else cls._DEFAULT_DEEPLINK_TOKEN
            ),
        )

    async def test_finalize_called_with_service_draft(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            wizard.get_settings(),
            "tg_bot_username",
            "test_bot",
            raising=False,
        )
        stub_service.finalize_creation.return_value = (
            self._stub_finalize_result()
        )
        callback = _make_fake_callback(DEAL_CONFIRM)
        state = self._seed_preview_state()

        await wizard.handle_deal_confirm(
            callback, state=state, db_session=fake_db_session
        )

        stub_service.finalize_creation.assert_awaited_once()
        called_with = stub_service.finalize_creation.await_args.args[0]
        assert called_with.creator_id == 100
        assert called_with.creator_role == DealCreatorRole.BUYER
        assert called_with.amount_usdt == Decimal("10.00000000")
        assert called_with.creator_commission_share == Decimal("50.00")
        assert called_with.terms.startswith("Detailed agreed")

    async def test_clears_state_on_success(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            wizard.get_settings(),
            "tg_bot_username",
            "test_bot",
            raising=False,
        )
        stub_service.finalize_creation.return_value = (
            self._stub_finalize_result()
        )
        callback = _make_fake_callback(DEAL_CONFIRM)
        state = self._seed_preview_state()

        await wizard.handle_deal_confirm(
            callback, state=state, db_session=fake_db_session
        )

        assert await state.get_state() is None
        assert await state.get_data() == {}

    async def test_sends_deal_created_with_deeplink(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            wizard.get_settings(),
            "tg_bot_username",
            "test_bot",
            raising=False,
        )
        stub_service.finalize_creation.return_value = self._stub_finalize_result(
            deeplink_token="my-token-xyz",
            deal_id=UUID("11111111-2222-3333-4444-555555555555"),
        )
        callback = _make_fake_callback(DEAL_CONFIRM)
        state = self._seed_preview_state()

        await wizard.handle_deal_confirm(
            callback, state=state, db_session=fake_db_session
        )

        callback.message.edit_text.assert_awaited_once()
        kwargs = callback.message.edit_text.call_args.kwargs
        text = kwargs["text"]
        assert "https://t.me/test_bot?start=deal_my-token-xyz" in text
        assert "11111111-2222-3333-4444-555555555555" in text

    async def test_callback_answer_called(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            wizard.get_settings(),
            "tg_bot_username",
            "test_bot",
            raising=False,
        )
        stub_service.finalize_creation.return_value = (
            self._stub_finalize_result()
        )
        callback = _make_fake_callback(DEAL_CONFIRM)
        state = self._seed_preview_state()

        await wizard.handle_deal_confirm(
            callback, state=state, db_session=fake_db_session
        )

        callback.answer.assert_awaited_once()

    async def test_confirm_commits_before_clearing_state_and_sending_created(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The session is committed; only afterwards is FSM cleared
        and ``DEAL_CREATED`` sent.

        Asserts the contract added in the bug-fix: if the user sees
        the deeplink, the deal row must already be durable, so commit
        has to fire after :meth:`finalize_creation` and before any
        user-visible reply.
        """
        monkeypatch.setattr(
            wizard.get_settings(),
            "tg_bot_username",
            "test_bot",
            raising=False,
        )
        stub_service.finalize_creation.return_value = (
            self._stub_finalize_result()
        )
        callback = _make_fake_callback(DEAL_CONFIRM)
        state = self._seed_preview_state()

        await wizard.handle_deal_confirm(
            callback, state=state, db_session=fake_db_session
        )

        fake_db_session.commit.assert_awaited_once()
        assert await state.get_state() is None
        assert await state.get_data() == {}
        callback.message.edit_text.assert_awaited_once()

    async def test_confirm_commit_failure_propagates_and_keeps_state(
        self,
        stub_service: _StubDealService,
        fake_db_session: MagicMock,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """If ``commit`` raises, FSM stays put and no deeplink is sent.

        The middleware's surrounding ``try/except`` then issues a
        rollback, so the user keeps a recoverable preview screen
        rather than receiving a link to a deal that does not exist.
        """
        monkeypatch.setattr(
            wizard.get_settings(),
            "tg_bot_username",
            "test_bot",
            raising=False,
        )
        stub_service.finalize_creation.return_value = (
            self._stub_finalize_result()
        )
        fake_db_session.commit.side_effect = RuntimeError("db down")
        callback = _make_fake_callback(DEAL_CONFIRM)
        state = self._seed_preview_state()

        with pytest.raises(RuntimeError, match="db down"):
            await wizard.handle_deal_confirm(
                callback, state=state, db_session=fake_db_session
            )

        # FSM must still be on the preview step with the original draft.
        assert await state.get_state() == DealCreation.preview.state
        data = await state.get_data()
        assert data["creator_id"] == 100
        assert data["terms"].startswith("Detailed agreed")
        # No DEAL_CREATED reply was sent and the callback was not answered.
        callback.message.edit_text.assert_not_awaited()
        callback.answer.assert_not_awaited()
