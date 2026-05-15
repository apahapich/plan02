"""Handler for the /start command in private chats."""

from __future__ import annotations

from aiogram import Router
from aiogram.filters import CommandStart
from aiogram.types import Message

from src.bot.keyboards.inline import main_menu_keyboard
from src.bot.texts import QUICK_MENU_TITLE, START_WELCOME
from src.core.models import User

router = Router(name="private:start")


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


router.message.register(handle_start, CommandStart())

__all__ = ["handle_start", "router"]
