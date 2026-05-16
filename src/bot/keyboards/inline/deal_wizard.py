"""Inline keyboards for the deal-creation wizard.

This module defines:

* The stable ``callback_data`` constants the wizard uses on every step.
  Handlers (added in a later subtask) must reference these constants
  rather than re-typing the string literals.
* The four inline keyboards rendered by the wizard:

  - :func:`deal_role_keyboard` -- step 1/6 (buyer / seller).
  - :func:`deal_commission_keyboard` -- step 3/6 (0 / 25 / 50 / 75 / 100).
  - :func:`deal_back_cancel_keyboard` -- generic back / cancel for steps
    that expect free-form text input (amount, terms).
  - :func:`deal_preview_keyboard` -- step 5/6 (confirm / back / cancel).

The module is ASCII-only: all Russian button labels are emitted via
``\\u``/``\\U`` escapes, matching the convention established in
:mod:`src.bot.keyboards.inline.main_menu`.  No handlers are registered
here; this module is purely UI plumbing.
"""

from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ---------------------------------------------------------------------------
# callback_data constants
# ---------------------------------------------------------------------------

DEAL_CREATE = "deal:create"
"""Callback fired by the main-menu "Create deal" button.

Handlers will react by initialising the wizard FSM and showing
:func:`deal_role_keyboard`.
"""

DEAL_CANCEL = "deal:cancel"
"""Callback for the universal "Cancel" button.

Present on every wizard step. The handler clears FSM state and
returns the user to the main menu.
"""

DEAL_BACK = "deal:back"
"""Callback for the universal "Back" button.

Present on every step after step 1. The handler rewinds the FSM one
state back and re-renders the previous screen.
"""

# Step 1/6 -- role selection.
DEAL_ROLE_BUYER = "deal:role:buyer"
"""Callback fired when the user picks the buyer role on step 1/6."""

DEAL_ROLE_SELLER = "deal:role:seller"
"""Callback fired when the user picks the seller role on step 1/6."""

# Step 3/6 -- commission share selection.
DEAL_COMMISSION_0 = "deal:commission:0"
"""Callback for the 0%/100% commission split on step 3/6."""

DEAL_COMMISSION_25 = "deal:commission:25"
"""Callback for the 25%/75% commission split on step 3/6."""

DEAL_COMMISSION_50 = "deal:commission:50"
"""Callback for the 50%/50% commission split on step 3/6."""

DEAL_COMMISSION_75 = "deal:commission:75"
"""Callback for the 75%/25% commission split on step 3/6."""

DEAL_COMMISSION_100 = "deal:commission:100"
"""Callback for the 100%/0% commission split on step 3/6."""

# Step 5/6 -- preview / confirmation.
DEAL_CONFIRM = "deal:confirm"
"""Callback for the "Confirm and send" button on the preview step.

The handler calls
:meth:`~src.core.services.deal_service.DealService.finalize_creation`,
clears FSM state, and shows the deeplink message (step 6/6).
"""

# ---------------------------------------------------------------------------
# Button labels (ASCII-only source via Unicode escapes).
#
# The runtime strings include Cyrillic glyphs and emoji; the source code
# is kept ASCII-only by emitting each non-ASCII codepoint as a
# ``\\u``/``\\U`` escape, mirroring the convention used in main_menu.py.
# Each label is annotated with a transliteration so reviewers can tell
# what the buttons say without rendering the file.
# ---------------------------------------------------------------------------

# label: "[shopping cart] Pokupatel" (translit. of Russian "buyer")
_BTN_BUYER = (
    "\U0001f6d2 \u041f\u043e\u043a\u0443\u043f\u0430\u0442\u0435\u043b\u044c"
)

# label: "[briefcase] Prodavets" (translit. of Russian "seller")
_BTN_SELLER = "\U0001f4bc \u041f\u0440\u043e\u0434\u0430\u0432\u0435\u0446"

# label: "[red cross] Otmena" (translit. of Russian "cancel")
_BTN_CANCEL = "\u274c \u041e\u0442\u043c\u0435\u043d\u0430"

# label: "[left arrow] Nazad" (translit. of Russian "back")
_BTN_BACK = "\u2b05 \u041d\u0430\u0437\u0430\u0434"

# label: "[check] Podtverdit i otpravit" (translit. of "confirm and send")
_BTN_CONFIRM = (
    "\u2705 \u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u044c"
    " \u0438 \u043e\u0442\u043f\u0440\u0430\u0432\u0438\u0442\u044c"
)

_BTN_COMMISSION_0 = "0%"
_BTN_COMMISSION_25 = "25%"
_BTN_COMMISSION_50 = "50%"
_BTN_COMMISSION_75 = "75%"
_BTN_COMMISSION_100 = "100%"


# ---------------------------------------------------------------------------
# Keyboards
# ---------------------------------------------------------------------------


def deal_role_keyboard() -> InlineKeyboardMarkup:
    """Build the step 1/6 keyboard (role selection).

    Layout:

    * Row 1: Buyer | Seller.
    * Row 2: Cancel (full width).

    Returns:
        A fully constructed :class:`InlineKeyboardMarkup` whose buttons
        emit :data:`DEAL_ROLE_BUYER`, :data:`DEAL_ROLE_SELLER`, and
        :data:`DEAL_CANCEL` respectively.
    """
    builder = InlineKeyboardBuilder()
    builder.button(text=_BTN_BUYER, callback_data=DEAL_ROLE_BUYER)
    builder.button(text=_BTN_SELLER, callback_data=DEAL_ROLE_SELLER)
    builder.button(text=_BTN_CANCEL, callback_data=DEAL_CANCEL)
    builder.adjust(2, 1)
    return builder.as_markup()


def deal_commission_keyboard() -> InlineKeyboardMarkup:
    """Build the step 3/6 keyboard (commission share).

    Layout (per ``docs/03_deal_wizard.md``):

    * Row 1: 0% | 25% | 50%.
    * Row 2: 75% | 100%.
    * Row 3: Back | Cancel.

    Returns:
        A fully constructed :class:`InlineKeyboardMarkup` whose buttons
        emit :data:`DEAL_COMMISSION_0` ... :data:`DEAL_COMMISSION_100`,
        :data:`DEAL_BACK`, and :data:`DEAL_CANCEL`.
    """
    builder = InlineKeyboardBuilder()
    builder.button(text=_BTN_COMMISSION_0, callback_data=DEAL_COMMISSION_0)
    builder.button(text=_BTN_COMMISSION_25, callback_data=DEAL_COMMISSION_25)
    builder.button(text=_BTN_COMMISSION_50, callback_data=DEAL_COMMISSION_50)
    builder.button(text=_BTN_COMMISSION_75, callback_data=DEAL_COMMISSION_75)
    builder.button(text=_BTN_COMMISSION_100, callback_data=DEAL_COMMISSION_100)
    builder.button(text=_BTN_BACK, callback_data=DEAL_BACK)
    builder.button(text=_BTN_CANCEL, callback_data=DEAL_CANCEL)
    builder.adjust(3, 2, 2)
    return builder.as_markup()


def deal_back_cancel_keyboard() -> InlineKeyboardMarkup:
    """Build the generic "Back / Cancel" keyboard for free-text steps.

    Used on step 2/6 (amount) and step 4/6 (terms), where the next
    action is the user typing a message rather than tapping a button.

    Layout:

    * Row 1: Back | Cancel.

    Returns:
        A fully constructed :class:`InlineKeyboardMarkup` whose buttons
        emit :data:`DEAL_BACK` and :data:`DEAL_CANCEL`.
    """
    builder = InlineKeyboardBuilder()
    builder.button(text=_BTN_BACK, callback_data=DEAL_BACK)
    builder.button(text=_BTN_CANCEL, callback_data=DEAL_CANCEL)
    builder.adjust(2)
    return builder.as_markup()


def deal_preview_keyboard() -> InlineKeyboardMarkup:
    """Build the step 5/6 keyboard (preview / confirm).

    Layout:

    * Row 1: Confirm and send (full width, primary action).
    * Row 2: Back | Cancel.

    Returns:
        A fully constructed :class:`InlineKeyboardMarkup` whose buttons
        emit :data:`DEAL_CONFIRM`, :data:`DEAL_BACK`, and
        :data:`DEAL_CANCEL`.
    """
    builder = InlineKeyboardBuilder()
    builder.button(text=_BTN_CONFIRM, callback_data=DEAL_CONFIRM)
    builder.button(text=_BTN_BACK, callback_data=DEAL_BACK)
    builder.button(text=_BTN_CANCEL, callback_data=DEAL_CANCEL)
    builder.adjust(1, 2)
    return builder.as_markup()


__all__ = [
    "DEAL_BACK",
    "DEAL_CANCEL",
    "DEAL_COMMISSION_0",
    "DEAL_COMMISSION_25",
    "DEAL_COMMISSION_50",
    "DEAL_COMMISSION_75",
    "DEAL_COMMISSION_100",
    "DEAL_CONFIRM",
    "DEAL_CREATE",
    "DEAL_ROLE_BUYER",
    "DEAL_ROLE_SELLER",
    "deal_back_cancel_keyboard",
    "deal_commission_keyboard",
    "deal_preview_keyboard",
    "deal_role_keyboard",
]
