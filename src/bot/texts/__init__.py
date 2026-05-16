"""User-facing text strings package.

Import from the language-specific module directly, or use the re-exports
from this package for convenience.
"""

from src.bot.texts.ru import (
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
    QUICK_MENU_TITLE,
    START_WELCOME,
)

__all__ = [
    "DEAL_CANCELLED",
    "DEAL_CREATED",
    "DEAL_ERROR_GENERIC",
    "DEAL_ERROR_INCOMPLETE",
    "DEAL_ERROR_INVALID_AMOUNT",
    "DEAL_ERROR_INVALID_TERMS",
    "DEAL_PREVIEW",
    "DEAL_STEP_AMOUNT",
    "DEAL_STEP_COMMISSION",
    "DEAL_STEP_ROLE",
    "DEAL_STEP_TERMS",
    "QUICK_MENU_TITLE",
    "START_WELCOME",
]
