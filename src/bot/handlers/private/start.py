"""Handlers for the ``/start`` command in private chats.

Two flavours of ``/start`` are wired here:

* Plain ``/start`` (no payload): the original welcome screen, registered
  via ``CommandStart()``.
* ``/start deal_<token>``: the partner-acceptance deeplink described in
  ``docs/03_deal_wizard.md``. Registered via
  ``CommandStart(deep_link=True)`` so it takes priority over the plain
  variant when aiogram receives a payload-bearing start command.

Boundary rules (mirrored from
:mod:`src.bot.handlers.private.deal_wizard`):

* The handler is thin: it parses the payload, hydrates the
  ``current_user`` / ``db_session`` injected by
  :class:`UserRegisterMiddleware`, delegates the business rules to
  :class:`~src.core.services.deal_service.DealService`, and translates
  the outcome into a single ``message.answer`` call.
* The acceptance is committed *before* anything user-visible happens,
  so the contract "if the user sees :data:`DEAL_ACCEPTED`, the deal is
  durably accepted" holds even if the surrounding middleware commit
  fails later.
* Domain exceptions (``DealNotFoundError`` /
  ``DealValidationError`` / ``DealAcceptanceError``) are mapped to
  user-facing strings; unexpected infrastructure errors propagate so
  the middleware can roll the session back.
* User-supplied ``terms`` are passed through :func:`html.escape` before
  being interpolated into the HTML reply, mirroring the rule in
  :mod:`src.bot.texts.ru`.
"""

from __future__ import annotations

import html
from typing import TYPE_CHECKING

from aiogram import Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import Message

from src.bot.config import get_settings
from src.bot.keyboards.inline import main_menu_keyboard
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
from src.core.models import DealCreatorRole, User
from src.core.repositories.deal_repo import DealRepository
from src.core.services.deal_service import DealService

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

router = Router(name="private:start")

# ---------------------------------------------------------------------------
# Localised role labels
# ---------------------------------------------------------------------------

# label: "Pokupatel" (translit. of Russian "buyer"); shown in the
# DEAL_ACCEPTED card. Kept ASCII-only at the source level via unicode
# escapes so this module stays ASCII-clean per project convention.
_ROLE_LABEL_BUYER = (
    "\u041f\u043e\u043a\u0443\u043f\u0430\u0442\u0435\u043b\u044c"
)

# label: "Prodavets" (translit. of Russian "seller").
_ROLE_LABEL_SELLER = "\u041f\u0440\u043e\u0434\u0430\u0432\u0435\u0446"

_DEAL_PAYLOAD_PREFIX = "deal_"
"""Prefix that marks a ``/start`` payload as a deal deeplink token."""


def _creator_role_label(creator_role: DealCreatorRole) -> str:
    """Return the user-facing label for the deal creator's role.

    Args:
        creator_role: The creator's :class:`DealCreatorRole`.

    Returns:
        The localised label (``"Pokupatel"`` / ``"Prodavets"``).
        Unknown values fall back to the underlying ``str`` form so the
        template still renders something sensible if a future enum
        member is added without updating this function.
    """
    if creator_role == DealCreatorRole.BUYER:
        return _ROLE_LABEL_BUYER
    if creator_role == DealCreatorRole.SELLER:
        return _ROLE_LABEL_SELLER
    return str(creator_role)


def _partner_role_label(creator_role: DealCreatorRole) -> str:
    """Return the user-facing label for the partner's role.

    The partner always plays the opposite side of the creator: if the
    creator is the buyer, the partner is the seller, and vice versa.

    Args:
        creator_role: The creator's :class:`DealCreatorRole`.

    Returns:
        The localised label of the opposite role. Unknown values fall
        back to the empty string for symmetry with
        :func:`_creator_role_label`.
    """
    if creator_role == DealCreatorRole.BUYER:
        return _ROLE_LABEL_SELLER
    if creator_role == DealCreatorRole.SELLER:
        return _ROLE_LABEL_BUYER
    return ""


def _build_deal_service(db_session: AsyncSession) -> DealService:
    """Construct a :class:`DealService` bound to the given session.

    Mirrors :func:`src.bot.handlers.private.deal_wizard._build_deal_service`
    so the deeplink-acceptance handler reads the same limits and
    commission as the wizard. Tests monkey-patch this helper to inject
    a stub service that does not touch the database.

    Args:
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware` via the handler ``data``
            dict.

    Returns:
        A fresh :class:`DealService` whose :meth:`accept_deeplink` will
        write to ``db_session``.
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


async def handle_start(
    message: Message,
    current_user: User | None = None,
) -> None:
    """Greet the user and display the main menu.

    The user record is already created / refreshed by
    :class:`UserRegisterMiddleware` before this handler runs; no DB
    access is needed here.

    ``current_user`` may be ``None`` for updates that bypass the
    middleware (e.g. tests without a live DB) - the handler degrades
    gracefully by falling back to the Telegram-level user id.

    Args:
        message: The incoming :class:`Message` from aiogram.
        current_user: The registered :class:`User` injected by
            :class:`UserRegisterMiddleware`, or ``None``.
    """
    if current_user is not None:
        user_id: int | str = current_user.id
    elif message.from_user is not None:
        user_id = message.from_user.id
    else:
        user_id = "unknown"

    text = f"{START_WELCOME.format(user_id=user_id)}\n\n{QUICK_MENU_TITLE}"
    await message.answer(
        text=text,
        reply_markup=main_menu_keyboard(),
    )


async def handle_start_deal(
    message: Message,
    command: CommandObject,
    current_user: User | None = None,
    db_session: AsyncSession | None = None,
) -> None:
    """Accept a deal on behalf of the user clicking ``/start deal_<token>``.

    This is the partner side of the wizard handoff described in
    ``docs/03_deal_wizard.md``: the deal creator received a deeplink
    from :func:`handle_deal_confirm` and forwarded it; the partner
    clicks it and lands here.

    The handler:

    1. Extracts the token from ``command.args``. If the payload does
       not carry the ``deal_`` prefix, falls back to the plain
       :func:`handle_start` greeting so the user is never left without
       a reply.
    2. Refuses with :data:`DEAL_ACCEPT_ERROR_GENERIC` when either
       ``current_user`` or ``db_session`` is missing - both are
       supplied by :class:`UserRegisterMiddleware` and their absence
       indicates a misconfigured dispatch chain rather than user
       error.
    3. Calls :meth:`DealService.accept_deeplink` to perform the
       acceptance under a row-level lock.
    4. ``await db_session.commit()`` *before* the user-visible reply,
       mirroring the contract added in :func:`handle_deal_confirm`:
       if the partner sees :data:`DEAL_ACCEPTED`, the row is durably
       updated. The middleware will commit again at the end of the
       dispatch cycle (no-op on an already-committed session). If
       ``commit`` raises, the exception propagates so the middleware
       rolls back the session and the partner does not receive a
       confirmation for an unaccepted deal.
    5. Renders :data:`DEAL_ACCEPTED` with the deal id, role labels,
       amount and HTML-escaped terms.

    Domain exceptions are mapped as follows:

    * :class:`DealNotFoundError` -> :data:`DEAL_ACCEPT_ERROR_NOT_FOUND`
      (the token does not exist).
    * :class:`DealValidationError` or :class:`DealAcceptanceError` ->
      :data:`DEAL_ACCEPT_ERROR_UNAVAILABLE` (the token is well-formed
      but the deal is in a state that forbids acceptance, the user is
      the creator, the deal is expired, etc.).

    Unexpected exceptions (database connection errors, bugs, ...)
    propagate so the middleware can roll the session back. The
    middleware does not send a user-facing reply on errors, so we
    accept the trade-off of an occasionally swallowed reply rather
    than risk double-replies or silent data loss.

    Args:
        message: The incoming ``/start`` :class:`Message`.
        command: aiogram-parsed command object whose ``args`` carries
            the deeplink payload (``"deal_<token>"`` for our flow).
        current_user: The registered :class:`User` injected by
            :class:`UserRegisterMiddleware`.
        db_session: An :class:`AsyncSession` injected by
            :class:`UserRegisterMiddleware`.
    """
    payload = command.args or ""
    if not payload.startswith(_DEAL_PAYLOAD_PREFIX):
        await handle_start(message, current_user=current_user)
        return

    token = payload.removeprefix(_DEAL_PAYLOAD_PREFIX)

    if current_user is None or db_session is None:
        await message.answer(text=DEAL_ACCEPT_ERROR_GENERIC)
        return

    service = _build_deal_service(db_session)

    try:
        result = await service.accept_deeplink(token, current_user.id)
    except DealNotFoundError:
        await message.answer(text=DEAL_ACCEPT_ERROR_NOT_FOUND)
        return
    except (DealAcceptanceError, DealValidationError):
        await message.answer(text=DEAL_ACCEPT_ERROR_UNAVAILABLE)
        return

    await db_session.commit()

    deal = result.deal
    text = DEAL_ACCEPTED.format(
        deal_id=deal.id,
        creator_role=_creator_role_label(deal.creator_role),
        partner_role=_partner_role_label(deal.creator_role),
        amount=str(deal.amount_usdt),
        terms=html.escape(deal.terms),
    )
    await message.answer(text=text)


router.message.register(handle_start_deal, CommandStart(deep_link=True))
router.message.register(handle_start, CommandStart())

__all__ = ["handle_start", "handle_start_deal", "router"]
