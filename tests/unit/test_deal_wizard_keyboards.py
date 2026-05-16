"""Unit tests for src/bot/keyboards/inline/deal_wizard.py.

Covers:

* The four keyboards each render the expected ``callback_data`` set:

    - role keyboard:       buyer / seller / cancel
    - commission keyboard: 0 / 25 / 50 / 75 / 100 / back / cancel
    - back-cancel keyboard:               back / cancel
    - preview keyboard:    confirm / back / cancel

* The exported ``callback_data`` constants are exactly the strings the
  spec requires (this is the contract between handlers and keyboards;
  drifting either side breaks the wizard silently).

The keyboards are pure data: ``InlineKeyboardMarkup`` instances are
inspected directly by walking ``inline_keyboard`` rows, no aiogram bot
or event loop is required.
"""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from src.bot.keyboards.inline import deal_wizard
from src.bot.keyboards.inline.deal_wizard import (
    DEAL_BACK,
    DEAL_CANCEL,
    DEAL_COMMISSION_0,
    DEAL_COMMISSION_25,
    DEAL_COMMISSION_50,
    DEAL_COMMISSION_75,
    DEAL_COMMISSION_100,
    DEAL_CONFIRM,
    DEAL_CREATE,
    DEAL_ROLE_BUYER,
    DEAL_ROLE_SELLER,
    deal_back_cancel_keyboard,
    deal_commission_keyboard,
    deal_preview_keyboard,
    deal_role_keyboard,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _collect_callbacks(markup: InlineKeyboardMarkup) -> list[str]:
    """Return every non-None ``callback_data`` in a keyboard, top to bottom."""
    out: list[str] = []
    for row in markup.inline_keyboard:
        for button in row:
            assert isinstance(button, InlineKeyboardButton)
            if button.callback_data is not None:
                out.append(button.callback_data)
    return out


# ---------------------------------------------------------------------------
# Callback constant values
# ---------------------------------------------------------------------------


class TestCallbackConstants:
    """The exported constants must be the exact strings the spec mandates."""

    def test_deal_create(self) -> None:
        assert DEAL_CREATE == "deal:create"

    def test_deal_cancel(self) -> None:
        assert DEAL_CANCEL == "deal:cancel"

    def test_deal_back(self) -> None:
        assert DEAL_BACK == "deal:back"

    def test_role_buyer(self) -> None:
        assert DEAL_ROLE_BUYER == "deal:role:buyer"

    def test_role_seller(self) -> None:
        assert DEAL_ROLE_SELLER == "deal:role:seller"

    def test_commission_0(self) -> None:
        assert DEAL_COMMISSION_0 == "deal:commission:0"

    def test_commission_25(self) -> None:
        assert DEAL_COMMISSION_25 == "deal:commission:25"

    def test_commission_50(self) -> None:
        assert DEAL_COMMISSION_50 == "deal:commission:50"

    def test_commission_75(self) -> None:
        assert DEAL_COMMISSION_75 == "deal:commission:75"

    def test_commission_100(self) -> None:
        assert DEAL_COMMISSION_100 == "deal:commission:100"

    def test_deal_confirm(self) -> None:
        assert DEAL_CONFIRM == "deal:confirm"

    def test_constants_exported_from_package(self) -> None:
        """The package re-exports every constant handlers will need."""
        from src.bot.keyboards import inline as inline_pkg

        for name in (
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
        ):
            assert hasattr(inline_pkg, name), f"{name} missing from src.bot.keyboards.inline"


# ---------------------------------------------------------------------------
# deal_role_keyboard
# ---------------------------------------------------------------------------


class TestDealRoleKeyboard:
    """Step 1/6: role selection (buyer / seller / cancel)."""

    def test_returns_inline_keyboard_markup(self) -> None:
        assert isinstance(deal_role_keyboard(), InlineKeyboardMarkup)

    def test_contains_buyer_callback(self) -> None:
        assert DEAL_ROLE_BUYER in _collect_callbacks(deal_role_keyboard())

    def test_contains_seller_callback(self) -> None:
        assert DEAL_ROLE_SELLER in _collect_callbacks(deal_role_keyboard())

    def test_contains_cancel_callback(self) -> None:
        assert DEAL_CANCEL in _collect_callbacks(deal_role_keyboard())

    def test_exact_callback_set(self) -> None:
        """The role keyboard exposes exactly buyer / seller / cancel."""
        callbacks = sorted(_collect_callbacks(deal_role_keyboard()))
        assert callbacks == sorted([DEAL_ROLE_BUYER, DEAL_ROLE_SELLER, DEAL_CANCEL])

    def test_no_back_button(self) -> None:
        """Step 1/6 has no Back button -- there is no previous step."""
        assert DEAL_BACK not in _collect_callbacks(deal_role_keyboard())


# ---------------------------------------------------------------------------
# deal_commission_keyboard
# ---------------------------------------------------------------------------


class TestDealCommissionKeyboard:
    """Step 3/6: commission share (0 / 25 / 50 / 75 / 100 + back + cancel)."""

    def test_returns_inline_keyboard_markup(self) -> None:
        assert isinstance(deal_commission_keyboard(), InlineKeyboardMarkup)

    def test_contains_all_five_shares(self) -> None:
        callbacks = _collect_callbacks(deal_commission_keyboard())
        for cb in (
            DEAL_COMMISSION_0,
            DEAL_COMMISSION_25,
            DEAL_COMMISSION_50,
            DEAL_COMMISSION_75,
            DEAL_COMMISSION_100,
        ):
            assert cb in callbacks, f"{cb} not in commission keyboard"

    def test_contains_back(self) -> None:
        assert DEAL_BACK in _collect_callbacks(deal_commission_keyboard())

    def test_contains_cancel(self) -> None:
        assert DEAL_CANCEL in _collect_callbacks(deal_commission_keyboard())

    def test_exact_callback_set(self) -> None:
        """The commission keyboard exposes exactly the seven expected callbacks."""
        callbacks = sorted(_collect_callbacks(deal_commission_keyboard()))
        expected = sorted(
            [
                DEAL_COMMISSION_0,
                DEAL_COMMISSION_25,
                DEAL_COMMISSION_50,
                DEAL_COMMISSION_75,
                DEAL_COMMISSION_100,
                DEAL_BACK,
                DEAL_CANCEL,
            ]
        )
        assert callbacks == expected


# ---------------------------------------------------------------------------
# deal_back_cancel_keyboard
# ---------------------------------------------------------------------------


class TestDealBackCancelKeyboard:
    """Generic back/cancel keyboard for free-text steps (amount, terms)."""

    def test_returns_inline_keyboard_markup(self) -> None:
        assert isinstance(deal_back_cancel_keyboard(), InlineKeyboardMarkup)

    def test_contains_back(self) -> None:
        assert DEAL_BACK in _collect_callbacks(deal_back_cancel_keyboard())

    def test_contains_cancel(self) -> None:
        assert DEAL_CANCEL in _collect_callbacks(deal_back_cancel_keyboard())

    def test_exact_callback_set(self) -> None:
        callbacks = sorted(_collect_callbacks(deal_back_cancel_keyboard()))
        assert callbacks == sorted([DEAL_BACK, DEAL_CANCEL])

    def test_no_confirm_button(self) -> None:
        """Only the preview step is allowed to expose 'confirm'."""
        assert DEAL_CONFIRM not in _collect_callbacks(deal_back_cancel_keyboard())


# ---------------------------------------------------------------------------
# deal_preview_keyboard
# ---------------------------------------------------------------------------


class TestDealPreviewKeyboard:
    """Step 5/6: preview / confirm / back / cancel."""

    def test_returns_inline_keyboard_markup(self) -> None:
        assert isinstance(deal_preview_keyboard(), InlineKeyboardMarkup)

    def test_contains_confirm(self) -> None:
        assert DEAL_CONFIRM in _collect_callbacks(deal_preview_keyboard())

    def test_contains_back(self) -> None:
        assert DEAL_BACK in _collect_callbacks(deal_preview_keyboard())

    def test_contains_cancel(self) -> None:
        assert DEAL_CANCEL in _collect_callbacks(deal_preview_keyboard())

    def test_exact_callback_set(self) -> None:
        callbacks = sorted(_collect_callbacks(deal_preview_keyboard()))
        assert callbacks == sorted([DEAL_CONFIRM, DEAL_BACK, DEAL_CANCEL])

    def test_no_role_buttons(self) -> None:
        """Preview keyboard must not expose role re-selection callbacks."""
        callbacks = _collect_callbacks(deal_preview_keyboard())
        assert DEAL_ROLE_BUYER not in callbacks
        assert DEAL_ROLE_SELLER not in callbacks


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class TestPublicApi:
    """The four keyboard factories must be exported by name."""

    def test_factories_exported(self) -> None:
        for name in (
            "deal_role_keyboard",
            "deal_commission_keyboard",
            "deal_back_cancel_keyboard",
            "deal_preview_keyboard",
        ):
            assert hasattr(deal_wizard, name), f"{name} missing"

    def test_factories_from_inline_package(self) -> None:
        from src.bot.keyboards import inline as inline_pkg

        for name in (
            "deal_role_keyboard",
            "deal_commission_keyboard",
            "deal_back_cancel_keyboard",
            "deal_preview_keyboard",
        ):
            assert hasattr(inline_pkg, name), f"{name} missing from package"
