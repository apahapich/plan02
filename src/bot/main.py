"""Process entry-point for the Telegram bot.

Run with ``python -m src.bot.main``. Phase 0 only supports long
polling; the webhook branch is wired up so ``settings.tg_use_webhook``
is a meaningful switch but raises :class:`NotImplementedError` until
the aiohttp / nginx setup is delivered in Phase 7.

This module deliberately stays tiny - all dispatcher / bot
construction lives in :mod:`src.bot.loader` so that it can be tested
without touching real Telegram infrastructure.
"""

from __future__ import annotations

import asyncio

from loguru import logger

from src.bot.config import get_settings
from src.bot.loader import create_bot, create_dispatcher
from src.bot.logger import configure_logging


async def main() -> None:
    """Configure logging, build the dispatcher and start polling.

    The bot's HTTP session is always closed in a ``finally`` block so
    that ``Ctrl+C`` / SIGTERM during polling does not leak sockets.
    """
    settings = get_settings()
    configure_logging(settings)

    bot = create_bot(settings)
    dp = create_dispatcher()

    try:
        if settings.tg_use_webhook:
            raise NotImplementedError("Webhook mode will be implemented later")
        logger.info("Starting bot in polling mode")
        await dp.start_polling(bot)
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
