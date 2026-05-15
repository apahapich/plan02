"""Logging configuration using loguru."""

import sys

from loguru import logger

from src.bot.config import Settings

_TEXT_FORMAT = (
    "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
    "<level>{level: <8}</level> | "
    "<cyan>{module}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
    "<level>{message}</level>"
)


def configure_logging(settings: Settings) -> None:
    """Configure loguru logger based on application settings.

    Args:
        settings: Application settings instance. Secrets are never logged.
    """
    logger.remove()

    if settings.log_format == "json":
        logger.add(
            sys.stderr,
            level=settings.log_level,
            serialize=True,
        )
    else:
        logger.add(
            sys.stderr,
            level=settings.log_level,
            format=_TEXT_FORMAT,
            colorize=True,
        )
