"""Russian-language user-facing strings.

All text shown to users is defined here.  HTML markup is allowed because
the :class:`Bot` is configured with ``ParseMode.HTML``.

Rules:
- ``user_id`` is always substituted as ``int``; never embed raw
  ``first_name`` / ``username`` without ``html.escape``.
- Do NOT import aiogram here.
"""

START_WELCOME = (
    "<b>Добро пожаловать!</b>\n\n"
    "ℹ️ Я помогу безопасно провести сделку между сторонами.\n"
    "Текущая комиссия сервиса: 3%\n\n"
    "Ваш ID: <code>{user_id}</code>\n\n"
    "Выберите действие ниже ⬇️"
)

QUICK_MENU_TITLE = "⚡ Быстрое меню"

__all__ = ["QUICK_MENU_TITLE", "START_WELCOME"]
