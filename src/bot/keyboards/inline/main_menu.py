"""Main menu inline keyboard."""

from __future__ import annotations

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

# Button labels — Unicode escapes keep this file ASCII-only.
_BTN_DEAL_CREATE = (
    "\U0001f4c4 \u0421\u043e\u0437\u0434\u0430\u0442\u044c"
    " \u0441\u0434\u0435\u043b\u043a\u0443"
    " \xb7 \u043a\u043e\u043c\u0438\u0441\u0441\u0438\u044f 3%"
)
_BTN_PROFILE = "\U0001f464 \u041c\u043e\u0439 \u043f\u0440\u043e\u0444\u0438\u043b\u044c"
_BTN_REPUTATION = "\u2b50 \u0420\u0435\u043f\u0443\u0442\u0430\u0446\u0438\u044f"
_BTN_SUPPORT = "\U0001f198 \u041f\u043e\u0434\u0434\u0435\u0440\u0436\u043a\u0430"
_BTN_ADDITIONAL = (
    "\U0001f4ce \u0414\u043e\u043f\u043e\u043b\u043d\u0438"
    "\u0442\u0435\u043b\u044c\u043d\u043e"
)
_BTN_PROJECTS = (
    "\U0001f451 \u041d\u0430\u0448\u0438 \u043f\u0440\u043e\u0435\u043a\u0442\u044b"
)


def main_menu_keyboard() -> InlineKeyboardMarkup:
    """Build the main menu inline keyboard.

    Layout mirrors the competitor's quick-menu structure:

    * Row 1: Create deal (full width, shows 3% fee).
    * Row 2: My profile | Reputation.
    * Row 3: Support.
    * Row 4: Additional | Our projects.

    No callback logic is implemented yet; the ``callback_data`` values
    serve as stable identifiers for future handlers.

    Returns:
        A fully constructed :class:`InlineKeyboardMarkup`.
    """
    builder = InlineKeyboardBuilder()

    builder.button(text=_BTN_DEAL_CREATE, callback_data="deal:create")

    builder.button(text=_BTN_PROFILE, callback_data="profile:me")
    builder.button(text=_BTN_REPUTATION, callback_data="reputation:me")

    builder.button(text=_BTN_SUPPORT, callback_data="support:menu")

    builder.button(text=_BTN_ADDITIONAL, callback_data="additional:menu")
    builder.button(text=_BTN_PROJECTS, callback_data="projects:menu")

    builder.adjust(1, 2, 1, 2)

    return builder.as_markup()


__all__ = ["main_menu_keyboard"]
