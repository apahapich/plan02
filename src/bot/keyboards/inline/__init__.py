"""Inline keyboards package."""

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
from src.bot.keyboards.inline.main_menu import main_menu_keyboard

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
    "main_menu_keyboard",
]
