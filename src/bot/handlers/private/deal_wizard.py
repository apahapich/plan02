"""Telegram handlers for the deal-creation wizard (steps 1/6 - 6/6).

This module wires the aiogram-facing layer of the wizard described in
``docs/03_deal_wizard.md``:

* The ``deal:create`` callback from the main menu opens the wizard and
  asks the user for their role.
* Role / amount / commission / terms / preview / confirm are then
  driven by inline buttons and free-form messages, with the in-progress
  draft kept in :class:`~src.bot.states.deal.DealDraftState` form
  inside FSM storage.
* Confirmation finalises the draft via
  :meth:`~src.core.services.deal_service.DealService.finalize_creation`
  and replies with the ``/start deal_<token>`` deeplink (step 6/6).

Boundary rules:

* Handlers stay thin: they parse inbound updates, hydrate / persist a
  :class:`~src.bot.states.deal.DealDraftState`, delegate validation and
  finalisation to :class:`~src.core.services.deal_service.DealService`,
  and translate the result into a ``message.answer`` / ``edit_text``
  call. Anything resembling business logic must live in the service.
* The service is constructed via :func:`_build_deal_service` from the
  ``db_session`` injected by :class:`UserRegisterMiddleware` and the
  cached :class:`~src.bot.config.Settings` singleton. Tests replace
  this helper with a stub so they can exercise handlers without a
  database.
* User-supplied strings (terms, deeplinks) are passed through
  :func:`html.escape` before being interpolated into HTML templates.
* This module does **not** implement the partner-deeplink
  ``/start deal_<token>`` flow or the auto-expiration scheduler; those
  are separate subtasks (1.6 and 1.7).
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from src.bot.config import get_settings
from src.bot.keyboards.inline.deal_wizard import (
    DEAL_BACK,
    DEAL_CANCEL,
    DEAL_CONFIRM,
    DEAL_CREATE,
    DEAL_ROLE_BUYER,
    DEAL_ROLE_SELLER,
    deal_back_cancel_keyboard,
    deal_commission_keyboard,
    deal_preview_keyboard,
    deal_role_keyboard,
)
from src.bot.states.deal import DealCreation, DealDraftState
from src.bot.texts import (
    DEAL_CANCELLED,
    DEAL_CREATED,
    DEAL_ERROR_GENERIC,
    DEAL_ERROR_INCOMPLETE,
    DEAL_ERROR_INVALID_AMOUNT,
    DEAL_ERROR_INVALID_TERMS,
    DEAL_PREVIEW,
    DEAL_STEP_AMOUNT,
    DEAL_STEP_COMMISSION,
    DEAL_STEP_ROLE,
    DEAL_STEP_TERMS,
)
from src.core.exceptions import DealValidationError
from src.core.models import DealCreatorRole, User
from src.core.repositories.deal_repo import DealRepository
from src.core.services.deal_service import DealService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = Router(name="private:deal_wizard")
"""Router for every callback / message belonging to the wizard.

Included by :mod:`src.bot.handlers.private` after the ``start`` router
so that ``/start`` keeps priority over generic callback matchers.
"""

# ---------------------------------------------------------------------------
# Localised role labels
# ---------------------------------------------------------------------------

# label: "Pokupatel" (translit. of Russian "buyer"); shown inside the
# preview card and in DEAL_PREVIEW.format(role=...).
_ROLE_LABEL_BUYER = (
    "\u041f\u043e\u043a\u0443\u043f\u0430\u0442\u0435\u043b\u044c"
)

# label: "Prodavets" (translit. of Russian "seller").
_ROLE_LABEL_SELLER = "\u041f\u0440\u043e\u0434\u0430\u0432\u0435\u0446"


def _role_label(role_value: str | None) -> str:
    """Return the user-facing label for a stored role value.

    Args:
        role_value: ``"buyer"``, ``"seller"`` or ``None``.

    Returns:
        The localised label, or an empty string if ``role_value`` is
        ``None`` / unknown. The fallback keeps ``DEAL_PREVIEW.format``
        from raising on an incomplete draft - a separate validation
        path surfaces a friendlier error to the user.
    """
    if role_value == DealCreatorRole.BUYER.value:
        return _ROLE_LABEL_BUYER
    if role_value == DealCreatorRole.SELLER.value:
        return _ROLE_LABEL_SELLER
    return ""


# ---------------------------------------------------------------------------
# FSM helpers
# ---------------------------------------------------------------------------


async def _load_draft(state: FSMContext) -> DealDraftState:
    """Hydrate a :class:`DealDraftState` from FSM storage.

    Args:
        state: aiogram FSM context for the current chat / user.

    Returns:
        A :class:`DealDraftState` rebuilt from the dict returned by
        :meth:`FSMContext.get_data`.

    Raises:
        DealValidationError: If the FSM data is missing or carries an
            invalid ``creator_id`` (propagated from
            :meth:`DealDraftState.from_fsm_data`).
    """
    data = await state.get_data()
    return DealDraftState.from_fsm_data(data)


async def _save_draft(state: FSMContext, draft: DealDraftState) -> None:
    """Persist a draft into FSM storage.

    Overwrites whatever was previously stored for this user with the
    flat dict produced by :meth:`DealDraftState.to_fsm_data`. The FSM
    state value (waiting_role, waiting_amount, ...) is set separately
    by the caller via :meth:`FSMContext.set_state`.

    Args:
        state: aiogram FSM context.
        draft: The draft to serialise.
    """
    await state.update_data(**draft.to_fsm_data())


def _render_preview(draft: DealDraftState) -> str:
    """Render the step 5/6 preview card from a finished draft.

    The caller must ensure every required field on ``draft`` is set;
    this helper does not raise, but missing fields will appear blank
    in the rendered card.

    User-supplied ``terms`` are passed through :func:`html.escape`
    before being interpolated, mirroring the rule documented in
    :mod:`src.bot.texts.ru`.

    Args:
        draft: A populated :class:`DealDraftState`.

    Returns:
        The rendered preview text, ready to be sent verbatim with
        ``parse_mode=HTML``.
    """
    role = _role_label(draft.creator_role)
    amount = draft.amount_usdt or ""
    commission_share = draft.creator_commission_share or ""
    terms = html.escape(draft.terms or "")
    return DEAL_PREVIEW.format(
        role=role,
        amount=amount,
        commission_share=commission_share,
        terms=terms,
    )


def _build_deal_service(db_session: AsyncSession) -> DealService:
    """Construct a :class:`DealService` bound to the given session.

    Wraps the small amount of glue required to translate the cached
    :class:`Settings` into the explicit limits / commission values the
    service expects, so handlers can stay one-liners. Tests
    monkey-patch this helper to inject a stub service that does not
    touch the database.

    Args:
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware` via the handler ``data``
            dict.

    Returns:
        A fresh :class:`DealService` whose
        :meth:`~DealService.finalize_creation` will write to
        ``db_session``.
    """
    settings = get_settings()
    deal_repo = DealRepository(db_session)
    return DealService(
        deal_repo,
        commission_pct=settings.commission_pct,
        min_deal_amount_usdt=settings.min_deal_amount_usdt,
        max_deal_amount_usdt=settings.max_deal_amount_usdt,
        deal_timeout_minutes=settings.deal_timeout_minutes,
    )


async def _edit_or_answer(
    callback: CallbackQuery,
    text: str,
    reply_markup: object | None = None,
) -> None:
    """Replace the current step screen, falling back to a fresh message.

    Wizard transitions normally edit the previous bot message in place
    so the chat does not fill up with stale step cards. When that is
    impossible (no inline message attached, expired, message-not-modified,
    ...), we send a new message instead - the FSM keeps the wizard
    moving either way.

    Args:
        callback: The callback being answered.
        text: HTML text to display.
        reply_markup: Optional inline keyboard.
    """
    message = callback.message
    if message is None:
        return
    try:
        await message.edit_text(text=text, reply_markup=reply_markup)
    except Exception:
        await message.answer(text=text, reply_markup=reply_markup)


# ---------------------------------------------------------------------------
# A. Start wizard
# ---------------------------------------------------------------------------


@router.callback_query(F.data == DEAL_CREATE)
async def handle_deal_create(
    callback: CallbackQuery,
    state: FSMContext,
    current_user: User | None = None,
) -> None:
    """Open the wizard and ask the user for their role (step 1/6).

    Clears any previous wizard state, seeds a fresh
    :class:`DealDraftState` with ``creator_id``, and shows the role
    selection keyboard. ``current_user`` comes from
    :class:`UserRegisterMiddleware`; when it is missing we fall back to
    the Telegram-level user id so the handler degrades gracefully in
    tests.

    Args:
        callback: The ``deal:create`` callback query.
        state: FSM context for this user.
        current_user: Registered :class:`User` injected by the
            middleware, or ``None``.
    """
    if current_user is not None:
        creator_id = current_user.id
    elif callback.from_user is not None:
        creator_id = callback.from_user.id
    else:
        await callback.answer()
        return

    await state.clear()
    draft = DealDraftState(creator_id=creator_id)
    await state.set_state(DealCreation.waiting_role)
    await _save_draft(state, draft)
    await _edit_or_answer(
        callback,
        text=DEAL_STEP_ROLE,
        reply_markup=deal_role_keyboard(),
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# B. Cancel wizard
# ---------------------------------------------------------------------------


@router.callback_query(F.data == DEAL_CANCEL)
async def handle_deal_cancel(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Abort the wizard at any step and clear FSM state.

    The DB-side deal (if any) is not yet created at this point - the
    wizard inserts the row only on confirm - so cancelling is a pure
    in-memory wipe.

    Args:
        callback: The ``deal:cancel`` callback query.
        state: FSM context for this user.
    """
    await state.clear()
    await _edit_or_answer(callback, text=DEAL_CANCELLED)
    await callback.answer()


# ---------------------------------------------------------------------------
# C. Role selected
# ---------------------------------------------------------------------------


@router.callback_query(F.data.in_({DEAL_ROLE_BUYER, DEAL_ROLE_SELLER}))
async def handle_deal_role_selected(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Persist the chosen role and advance to step 2/6 (amount).

    Args:
        callback: One of the role-selection callbacks
            (``deal:role:buyer`` / ``deal:role:seller``).
        state: FSM context for this user.
    """
    if callback.data == DEAL_ROLE_BUYER:
        role = DealCreatorRole.BUYER
    elif callback.data == DEAL_ROLE_SELLER:
        role = DealCreatorRole.SELLER
    else:
        await callback.answer()
        return

    try:
        draft = await _load_draft(state)
    except DealValidationError:
        await state.clear()
        await _edit_or_answer(callback, text=DEAL_ERROR_INCOMPLETE)
        await callback.answer()
        return

    draft.creator_role = role.value
    await _save_draft(state, draft)
    await state.set_state(DealCreation.waiting_amount)
    await _edit_or_answer(
        callback,
        text=DEAL_STEP_AMOUNT,
        reply_markup=deal_back_cancel_keyboard(),
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# D. Amount message
# ---------------------------------------------------------------------------


@router.message(DealCreation.waiting_amount)
async def handle_deal_amount(
    message: Message,
    state: FSMContext,
    db_session: AsyncSession | None = None,
) -> None:
    """Validate and persist the amount entered on step 2/6.

    The amount is parsed via :meth:`DealService.set_amount`; on
    validation failure we keep the user in
    :data:`DealCreation.waiting_amount` and show the
    DEAL_ERROR_INVALID_AMOUNT prompt with a back / cancel keyboard.

    Args:
        message: The incoming text message with the typed amount.
        state: FSM context for this user.
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware`. ``set_amount`` does not
            actually touch the repo, but the wizard service is
            constructed against a real session for symmetry with the
            other steps.
    """
    if db_session is None:
        await state.clear()
        await message.answer(text=DEAL_ERROR_GENERIC)
        return

    text = message.text or ""

    try:
        draft = await _load_draft(state)
    except DealValidationError:
        await state.clear()
        await message.answer(text=DEAL_ERROR_INCOMPLETE)
        return

    service = _build_deal_service(db_session)
    try:
        service_draft = draft.to_service_draft()
        updated = service.set_amount(service_draft, text.strip())
    except DealValidationError:
        await message.answer(
            text=DEAL_ERROR_INVALID_AMOUNT,
            reply_markup=deal_back_cancel_keyboard(),
        )
        return

    if updated.amount_usdt is None:
        await message.answer(
            text=DEAL_ERROR_INVALID_AMOUNT,
            reply_markup=deal_back_cancel_keyboard(),
        )
        return

    draft.amount_usdt = str(updated.amount_usdt)
    await _save_draft(state, draft)
    await state.set_state(DealCreation.waiting_commission_share)
    await message.answer(
        text=DEAL_STEP_COMMISSION,
        reply_markup=deal_commission_keyboard(),
    )


# ---------------------------------------------------------------------------
# E. Commission selected
# ---------------------------------------------------------------------------


@router.callback_query(F.data.startswith("deal:commission:"))
async def handle_deal_commission_selected(
    callback: CallbackQuery,
    state: FSMContext,
    db_session: AsyncSession | None = None,
) -> None:
    """Persist the chosen commission share and advance to step 4/6.

    Args:
        callback: One of the ``deal:commission:N`` callbacks
            (N in {0, 25, 50, 75, 100}).
        state: FSM context for this user.
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware`. ``set_commission_share``
            does not actually touch the repo, but the service is
            constructed against a real session for symmetry.
    """
    if db_session is None:
        await callback.answer()
        return

    raw = callback.data or ""
    share_str = raw.removeprefix("deal:commission:")
    if not share_str:
        await callback.answer()
        return

    try:
        draft = await _load_draft(state)
    except DealValidationError:
        await state.clear()
        await _edit_or_answer(callback, text=DEAL_ERROR_INCOMPLETE)
        await callback.answer()
        return

    service = _build_deal_service(db_session)
    try:
        service_draft = draft.to_service_draft()
        updated = service.set_commission_share(service_draft, share_str)
    except DealValidationError:
        await callback.answer()
        return

    if updated.creator_commission_share is None:
        await callback.answer()
        return

    draft.creator_commission_share = str(updated.creator_commission_share)
    await _save_draft(state, draft)
    await state.set_state(DealCreation.waiting_terms)
    await _edit_or_answer(
        callback,
        text=DEAL_STEP_TERMS,
        reply_markup=deal_back_cancel_keyboard(),
    )
    await callback.answer()


# ---------------------------------------------------------------------------
# F. Terms message
# ---------------------------------------------------------------------------


@router.message(DealCreation.waiting_terms)
async def handle_deal_terms(
    message: Message,
    state: FSMContext,
    db_session: AsyncSession | None = None,
) -> None:
    """Validate and persist the terms entered on step 4/6.

    On validation failure (too short / too long / non-string), keep
    the user in :data:`DealCreation.waiting_terms` and show
    DEAL_ERROR_INVALID_TERMS. On success, render and show the preview
    card (step 5/6) and move FSM to :data:`DealCreation.preview`.

    Args:
        message: The incoming text message with the typed terms.
        state: FSM context for this user.
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware`. ``set_terms`` does not
            actually touch the repo, but the service is constructed
            against a real session for symmetry.
    """
    if db_session is None:
        await state.clear()
        await message.answer(text=DEAL_ERROR_GENERIC)
        return

    text = message.text or ""

    try:
        draft = await _load_draft(state)
    except DealValidationError:
        await state.clear()
        await message.answer(text=DEAL_ERROR_INCOMPLETE)
        return

    service = _build_deal_service(db_session)
    try:
        service_draft = draft.to_service_draft()
        updated = service.set_terms(service_draft, text)
    except DealValidationError:
        await message.answer(
            text=DEAL_ERROR_INVALID_TERMS,
            reply_markup=deal_back_cancel_keyboard(),
        )
        return

    if updated.terms is None:
        await message.answer(
            text=DEAL_ERROR_INVALID_TERMS,
            reply_markup=deal_back_cancel_keyboard(),
        )
        return

    draft.terms = updated.terms
    await _save_draft(state, draft)
    await state.set_state(DealCreation.preview)
    await message.answer(
        text=_render_preview(draft),
        reply_markup=deal_preview_keyboard(),
    )


# ---------------------------------------------------------------------------
# G. Back button
# ---------------------------------------------------------------------------


@router.callback_query(F.data == DEAL_BACK)
async def handle_deal_back(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    """Step the wizard one screen back and re-render the previous step.

    Mapping (current state -> previous state / screen):

    * ``waiting_amount``           -> ``waiting_role`` (step 1/6)
    * ``waiting_commission_share`` -> ``waiting_amount`` (step 2/6)
    * ``waiting_terms``            -> ``waiting_commission_share`` (3/6)
    * ``preview``                  -> ``waiting_terms`` (step 4/6)

    From any other (unexpected) state we clear the FSM and surface
    :data:`DEAL_ERROR_INCOMPLETE` so the user can restart cleanly.

    Args:
        callback: The ``deal:back`` callback query.
        state: FSM context for this user.
    """
    current_state = await state.get_state()

    if current_state == DealCreation.waiting_amount.state:
        await state.set_state(DealCreation.waiting_role)
        await _edit_or_answer(
            callback,
            text=DEAL_STEP_ROLE,
            reply_markup=deal_role_keyboard(),
        )
    elif current_state == DealCreation.waiting_commission_share.state:
        await state.set_state(DealCreation.waiting_amount)
        await _edit_or_answer(
            callback,
            text=DEAL_STEP_AMOUNT,
            reply_markup=deal_back_cancel_keyboard(),
        )
    elif current_state == DealCreation.waiting_terms.state:
        await state.set_state(DealCreation.waiting_commission_share)
        await _edit_or_answer(
            callback,
            text=DEAL_STEP_COMMISSION,
            reply_markup=deal_commission_keyboard(),
        )
    elif current_state == DealCreation.preview.state:
        await state.set_state(DealCreation.waiting_terms)
        await _edit_or_answer(
            callback,
            text=DEAL_STEP_TERMS,
            reply_markup=deal_back_cancel_keyboard(),
        )
    else:
        await state.clear()
        await _edit_or_answer(callback, text=DEAL_ERROR_INCOMPLETE)

    await callback.answer()


# ---------------------------------------------------------------------------
# H. Confirm
# ---------------------------------------------------------------------------


@router.callback_query(F.data == DEAL_CONFIRM, DealCreation.preview)
async def handle_deal_confirm(
    callback: CallbackQuery,
    state: FSMContext,
    db_session: AsyncSession | None = None,
) -> None:
    """Finalise the wizard and reply with the partner deeplink (step 6/6).

    Steps performed:

    1. Hydrate the draft from FSM storage.
    2. Build a :class:`DealService` against ``db_session``.
    3. Call :meth:`DealService.finalize_creation`.
    4. ``await db_session.commit()`` -- explicitly persist the deal
       *before* anything user-visible happens. The wrapping
       :class:`UserRegisterMiddleware` will commit again at the end
       of the dispatch cycle, but waiting for that point would mean
       handing the user a deeplink to a deal that does not yet exist
       in the database (and would never exist if the deferred commit
       failed). Committing here keeps the contract "if the user sees
       :data:`DEAL_CREATED`, the deal row is durable" intact. If
       :meth:`AsyncSession.commit` raises, the exception propagates
       out of the handler so the middleware rolls the session back
       and FSM stays on the preview step, letting the user retry.
    5. Clear FSM state.
    6. Reply with :data:`DEAL_CREATED` populated with the deal id and
       the ``/start deal_<token>`` deeplink.

    Args:
        callback: The ``deal:confirm`` callback query.
        state: FSM context for this user.
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware`; required to actually
            create the deal.
    """
    if db_session is None:
        await _edit_or_answer(callback, text=DEAL_ERROR_GENERIC)
        await callback.answer()
        return

    try:
        draft = await _load_draft(state)
    except DealValidationError:
        await state.clear()
        await _edit_or_answer(callback, text=DEAL_ERROR_INCOMPLETE)
        await callback.answer()
        return

    settings = get_settings()
    bot_username = settings.tg_bot_username
    if not bot_username:
        await _edit_or_answer(callback, text=DEAL_ERROR_GENERIC)
        await callback.answer()
        return

    try:
        service_draft = draft.to_service_draft()
    except DealValidationError:
        await state.clear()
        await _edit_or_answer(callback, text=DEAL_ERROR_INCOMPLETE)
        await callback.answer()
        return

    service = _build_deal_service(db_session)
    try:
        result = await service.finalize_creation(service_draft)
    except DealValidationError:
        await state.clear()
        await _edit_or_answer(callback, text=DEAL_ERROR_INCOMPLETE)
        await callback.answer()
        return

    await db_session.commit()

    await state.clear()

    deeplink = f"https://t.me/{bot_username}?start=deal_{result.deeplink_token}"
    text = DEAL_CREATED.format(
        deal_id=result.deal.id,
        deeplink=html.escape(deeplink),
        expires_minutes=settings.deal_timeout_minutes,
    )
    await _edit_or_answer(callback, text=text)
    await callback.answer()


__all__ = [
    "handle_deal_amount",
    "handle_deal_back",
    "handle_deal_cancel",
    "handle_deal_commission_selected",
    "handle_deal_confirm",
    "handle_deal_create",
    "handle_deal_role_selected",
    "handle_deal_terms",
    "router",
]
