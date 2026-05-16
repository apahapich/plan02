"""Integration smoke-test: deal creation flow end-to-end without Telegram network.

Full local flow under test
--------------------------
1. ``creator`` drives all 6 wizard handler steps against a real
   :class:`~sqlalchemy.ext.asyncio.AsyncSession` backed by an in-memory
   SQLite database (no PostgreSQL, no Telegram network).
2. :func:`~src.bot.handlers.private.deal_wizard.handle_deal_confirm` calls
   ``db_session.commit()``, persisting both the deal row and the ``created``
   :class:`~src.core.models.DealEvent` durably to the same SQLite connection.
3. A fresh session verifies the deal is present with status
   ``PENDING_PARTNER``.
4. A second session is used for the partner to call
   :func:`~src.bot.handlers.private.start.handle_start_deal`, which accepts
   the deal, commits, and replies with ``DEAL_ACCEPTED`` text.
5. A third session verifies the deal transitioned to ``ACCEPTED`` with
   ``partner_id`` set and a ``partner_joined``
   :class:`~src.core.models.DealEvent` present.
6. A separate test verifies that the creator cannot accept their own deal and
   receives ``DEAL_ACCEPT_ERROR_UNAVAILABLE``.

``get_settings`` is patched in both handler modules to return a
:class:`~types.SimpleNamespace` with test-safe values so the real
:class:`~src.bot.config.Settings` singleton (which requires real env vars) is
never consulted.  No middleware is invoked: users are created directly via
:class:`~src.core.repositories.user_repo.UserRepository` and injected into
the handlers as ``current_user`` / ``db_session`` keyword arguments.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from src.bot.handlers.private import deal_wizard as wizard
from src.bot.handlers.private.start import handle_start_deal
from src.bot.keyboards.inline.deal_wizard import (
    DEAL_COMMISSION_50,
    DEAL_CONFIRM,
    DEAL_CREATE,
    DEAL_ROLE_BUYER,
)
from src.bot.states.deal import DealCreation
from src.bot.texts import DEAL_ACCEPT_ERROR_UNAVAILABLE
from src.core.models import DealStatus
from src.core.repositories.deal_repo import DealRepository
from src.core.repositories.user_repo import UserRepository
from src.db.base import Base

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_CREATOR_ID: int = 10001
_PARTNER_ID: int = 10002

_TERMS_TEXT: str = (
    "Buyer transfers 100 USDT to the escrow service; seller delivers the digital "
    "goods within 24 hours of payment confirmation. Both parties agree to arbitration."
)

# ---------------------------------------------------------------------------
# FakeFSMContext (mirrors the unit-test version)
# ---------------------------------------------------------------------------


class FakeFSMContext:
    """Drop-in replacement for :class:`aiogram.fsm.context.FSMContext`.

    Mirrors the small slice of the real FSM context the wizard touches:
    ``set_state``, ``get_state``, ``update_data``, ``get_data``, ``clear``.
    All operations are in-memory; the methods are ``async`` to match aiogram.
    """

    def __init__(
        self,
        state: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> None:
        self._state: str | None = state
        self._data: dict[str, Any] = dict(data or {})

    async def set_state(self, state: Any = None) -> None:
        """Persist a new FSM state value."""
        if state is None:
            self._state = None
        elif hasattr(state, "state"):
            self._state = state.state
        else:
            self._state = str(state)

    async def get_state(self) -> str | None:
        """Return the current FSM state string."""
        return self._state

    async def update_data(self, **kwargs: Any) -> dict[str, Any]:
        """Merge keyword arguments into the stored FSM data dict."""
        self._data.update(kwargs)
        return dict(self._data)

    async def get_data(self) -> dict[str, Any]:
        """Return a copy of the stored FSM data dict."""
        return dict(self._data)

    async def set_data(self, data: dict[str, Any]) -> None:
        """Replace the stored FSM data dict wholesale."""
        self._data = dict(data)

    async def clear(self) -> None:
        """Wipe FSM state and data."""
        self._state = None
        self._data = {}


# ---------------------------------------------------------------------------
# Fake Telegram objects
# ---------------------------------------------------------------------------


def _make_fake_callback(
    data: str,
    *,
    user_id: int = _CREATOR_ID,
) -> MagicMock:
    """Return a fake :class:`~aiogram.types.CallbackQuery`.

    Args:
        data: The callback data string (e.g. ``"deal:create"``).
        user_id: Telegram user id for ``callback.from_user.id``.

    Returns:
        A :class:`~unittest.mock.MagicMock` with ``answer``,
        ``message.edit_text``, and ``message.answer`` as
        :class:`~unittest.mock.AsyncMock`.
    """
    callback = MagicMock()
    callback.data = data
    callback.answer = AsyncMock()

    from_user = MagicMock()
    from_user.id = user_id
    callback.from_user = from_user

    message = MagicMock()
    message.edit_text = AsyncMock()
    message.answer = AsyncMock()
    callback.message = message

    return callback


def _make_fake_message(text: str = "", *, user_id: int = _CREATOR_ID) -> MagicMock:
    """Return a fake :class:`~aiogram.types.Message`.

    Args:
        text: The message text (e.g. ``"100"`` for the amount step).
        user_id: Telegram user id for ``message.from_user.id``.

    Returns:
        A :class:`~unittest.mock.MagicMock` with ``answer`` as
        :class:`~unittest.mock.AsyncMock`.
    """
    msg = MagicMock()
    msg.text = text
    msg.answer = AsyncMock()

    from_user = MagicMock()
    from_user.id = user_id
    msg.from_user = from_user

    return msg


def _make_fake_user(user_id: int) -> MagicMock:
    """Return a fake ORM :class:`~src.core.models.User` with only ``.id`` set.

    Args:
        user_id: The Telegram user id to expose as ``.id``.
    """
    user = MagicMock()
    user.id = user_id
    return user


def _make_command(args: str | None) -> SimpleNamespace:
    """Return a stand-in for :class:`~aiogram.filters.CommandObject`.

    Only the ``args`` attribute is read by
    :func:`~src.bot.handlers.private.start.handle_start_deal`.

    Args:
        args: The deeplink payload string (e.g. ``"deal_<token>"``).
    """
    return SimpleNamespace(args=args)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
async def session_factory() -> Any:
    """Yield a session factory backed by a fresh in-memory SQLite engine.

    Creates all tables from :data:`~src.db.base.Base.metadata` before
    yielding and drops them + disposes the engine on teardown.
    :class:`~sqlalchemy.pool.StaticPool` keeps the single in-memory
    connection alive across sessions so that rows committed by one session
    are visible to the next.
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
def fake_settings(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Patch ``get_settings`` in wizard and start handlers.

    Replaces the real :func:`~src.bot.config.get_settings` function in
    both handler modules with a lambda that returns a
    :class:`~types.SimpleNamespace` carrying the exact attributes those
    handlers consume. This avoids loading the production
    :class:`~src.bot.config.Settings` (which requires real env vars).

    Returns:
        The fake settings object so tests can inspect or override attributes.
    """
    settings = SimpleNamespace(
        tg_bot_username="test_bot",
        commission_pct=Decimal("3.00"),
        min_deal_amount_usdt=Decimal("1"),
        max_deal_amount_usdt=Decimal("100000"),
        deal_timeout_minutes=15,
    )
    monkeypatch.setattr(
        "src.bot.handlers.private.deal_wizard.get_settings",
        lambda: settings,
    )
    monkeypatch.setattr(
        "src.bot.handlers.private.start.get_settings",
        lambda: settings,
    )
    return settings


# ---------------------------------------------------------------------------
# Wizard runner helper
# ---------------------------------------------------------------------------


async def _run_creator_wizard(
    session: AsyncSession,
    *,
    creator_id: int = _CREATOR_ID,
    amount_text: str = "100",
    commission_data: str = DEAL_COMMISSION_50,
    terms_text: str = _TERMS_TEXT,
) -> MagicMock:
    """Drive the creator through all 6 wizard handler steps.

    Uses a fresh :class:`FakeFSMContext` so each call is isolated. The
    :func:`~src.bot.handlers.private.deal_wizard.handle_deal_confirm`
    handler commits ``session`` internally; the caller should not commit
    again.

    Args:
        session: A real :class:`~sqlalchemy.ext.asyncio.AsyncSession`
            shared across all wizard steps (mirrors production behaviour
            where a single session spans the wizard).
        creator_id: Telegram user id of the wizard initiator.
        amount_text: Text message for the amount step (e.g. ``"100"``).
        commission_data: Callback data for the commission step
            (e.g. :data:`~src.bot.keyboards.inline.deal_wizard.DEAL_COMMISSION_50`).
        terms_text: Text message for the terms step. Must be at least
            30 characters after stripping.

    Returns:
        The confirm :class:`~unittest.mock.MagicMock` callback whose
        ``message.edit_text`` carries the ``DEAL_CREATED`` reply so the
        caller can assert the deeplink URL.
    """
    state = FakeFSMContext()
    creator_user = _make_fake_user(creator_id)

    # Step 1/6 -- open wizard, present role selection screen
    cb_create = _make_fake_callback(DEAL_CREATE, user_id=creator_id)
    await wizard.handle_deal_create(cb_create, state=state, current_user=creator_user)
    assert await state.get_state() == DealCreation.waiting_role.state

    # Step 2/6 -- select buyer role, advance to amount
    cb_role = _make_fake_callback(DEAL_ROLE_BUYER, user_id=creator_id)
    await wizard.handle_deal_role_selected(cb_role, state=state)
    assert await state.get_state() == DealCreation.waiting_amount.state

    # Step 3/6 -- enter amount
    msg_amount = _make_fake_message(amount_text, user_id=creator_id)
    await wizard.handle_deal_amount(msg_amount, state=state, db_session=session)
    assert await state.get_state() == DealCreation.waiting_commission_share.state

    # Step 4/6 -- select commission share
    cb_commission = _make_fake_callback(commission_data, user_id=creator_id)
    await wizard.handle_deal_commission_selected(cb_commission, state=state, db_session=session)
    assert await state.get_state() == DealCreation.waiting_terms.state

    # Step 5/6 -- enter terms, preview is shown
    msg_terms = _make_fake_message(terms_text, user_id=creator_id)
    await wizard.handle_deal_terms(msg_terms, state=state, db_session=session)
    assert await state.get_state() == DealCreation.preview.state

    # Step 6/6 -- confirm; commits session internally and clears FSM
    cb_confirm = _make_fake_callback(DEAL_CONFIRM, user_id=creator_id)
    await wizard.handle_deal_confirm(cb_confirm, state=state, db_session=session)
    assert await state.get_state() is None

    return cb_confirm


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestDealCreationFlow:
    """End-to-end smoke tests for the deal creation and acceptance flow."""

    async def test_creator_wizard_creates_pending_deal(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        fake_settings: SimpleNamespace,
    ) -> None:
        """Wizard flow persists a PENDING_PARTNER deal with a 'created' event.

        Asserts:
        - The confirm response embeds the ``/start deal_<token>`` deeplink.
        - Exactly one deal row exists with ``status == PENDING_PARTNER`` and
          no ``partner_id``.
        - At least one ``DealEvent`` with ``event_type == "created"`` exists.
        """
        async with session_factory() as wizard_session:
            user_repo = UserRepository(wizard_session)
            await user_repo.create_user(_CREATOR_ID, username="creator")

            cb_confirm = await _run_creator_wizard(wizard_session)

        # handle_deal_confirm committed; assert via a fresh session
        async with session_factory() as assert_session:
            deal_repo = DealRepository(assert_session)
            deals = await deal_repo.list_by_creator(_CREATOR_ID)
            assert len(deals) == 1
            deal = deals[0]
            events = await deal_repo.list_events(deal.id)

        assert deal.status == DealStatus.PENDING_PARTNER
        assert deal.creator_id == _CREATOR_ID
        assert deal.partner_id is None
        assert deal.deeplink_token

        # Deeplink URL must appear in the DEAL_CREATED reply
        edit_kwargs: dict[str, Any] = cb_confirm.message.edit_text.call_args.kwargs
        assert "https://t.me/test_bot?start=deal_" in edit_kwargs["text"]
        assert deal.deeplink_token in edit_kwargs["text"]

        # "created" event must be logged
        assert any(e.event_type == "created" for e in events)

    async def test_partner_deeplink_accepts_deal(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        fake_settings: SimpleNamespace,
    ) -> None:
        """Partner clicking the deeplink transitions the deal to ACCEPTED.

        Asserts:
        - ``deal.status == ACCEPTED`` after acceptance.
        - ``deal.partner_id == _PARTNER_ID``.
        - ``deal.accepted_at`` is not ``None``.
        - A ``partner_joined`` DealEvent exists.
        - The partner receives a reply that contains the deal id.
        """
        # -- creator wizard ---------------------------------------------------
        async with session_factory() as wizard_session:
            user_repo = UserRepository(wizard_session)
            await user_repo.create_user(_CREATOR_ID, username="creator")
            await _run_creator_wizard(wizard_session)

        # retrieve the deeplink token from a fresh session
        async with session_factory() as lookup_session:
            deals = await DealRepository(lookup_session).list_by_creator(_CREATOR_ID)
            deal_token: str = deals[0].deeplink_token

        # -- partner acceptance -----------------------------------------------
        partner_message = _make_fake_message(user_id=_PARTNER_ID)
        partner_command = _make_command(args=f"deal_{deal_token}")
        partner_user = _make_fake_user(_PARTNER_ID)

        async with session_factory() as partner_session:
            user_repo = UserRepository(partner_session)
            await user_repo.create_user(_PARTNER_ID, username="partner")

            await handle_start_deal(
                partner_message,
                command=partner_command,
                current_user=partner_user,
                db_session=partner_session,
            )

        # handle_start_deal committed; assert final state in a fresh session
        async with session_factory() as final_session:
            deal_repo = DealRepository(final_session)
            deals = await deal_repo.list_by_creator(_CREATOR_ID)
            final_deal = deals[0]
            events = await deal_repo.list_events(final_deal.id)

        assert final_deal.status == DealStatus.ACCEPTED
        assert final_deal.partner_id == _PARTNER_ID
        assert final_deal.accepted_at is not None

        partner_joined = [e for e in events if e.event_type == "partner_joined"]
        assert len(partner_joined) == 1

        # Partner received a reply that references the deal id
        partner_reply_kwargs: dict[str, Any] = partner_message.answer.call_args.kwargs
        assert str(final_deal.id) in partner_reply_kwargs["text"]

    async def test_creator_cannot_accept_own_deal(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        fake_settings: SimpleNamespace,
    ) -> None:
        """Creator clicking the deeplink receives DEAL_ACCEPT_ERROR_UNAVAILABLE.

        Asserts:
        - The reply text equals ``DEAL_ACCEPT_ERROR_UNAVAILABLE``.
        - The deal remains in ``PENDING_PARTNER`` (no state change).
        """
        # -- creator wizard ---------------------------------------------------
        async with session_factory() as wizard_session:
            user_repo = UserRepository(wizard_session)
            await user_repo.create_user(_CREATOR_ID, username="creator")
            await _run_creator_wizard(wizard_session)

        # retrieve token and deal id
        async with session_factory() as lookup_session:
            deals = await DealRepository(lookup_session).list_by_creator(_CREATOR_ID)
            deal_token = deals[0].deeplink_token
            deal_id = deals[0].id

        # -- creator attempts self-acceptance ---------------------------------
        creator_message = _make_fake_message(user_id=_CREATOR_ID)
        creator_command = _make_command(args=f"deal_{deal_token}")
        creator_user = _make_fake_user(_CREATOR_ID)

        async with session_factory() as self_accept_session:
            await handle_start_deal(
                creator_message,
                command=creator_command,
                current_user=creator_user,
                db_session=self_accept_session,
            )

        # Handler must have replied with the "unavailable" error text
        reply_kwargs: dict[str, Any] = creator_message.answer.call_args.kwargs
        assert reply_kwargs["text"] == DEAL_ACCEPT_ERROR_UNAVAILABLE

        # Deal must remain PENDING_PARTNER
        async with session_factory() as verify_session:
            unchanged = await DealRepository(verify_session).get_by_id(deal_id)

        assert unchanged is not None
        assert unchanged.status == DealStatus.PENDING_PARTNER
        assert unchanged.partner_id is None
