"""Pure utility functions shared across the core layer.

This package holds small, dependency-free helpers used by both
repositories and services. Anything more substantial (logging,
config, retry policies) lives in dedicated modules.
"""

from src.core.utils.usernames import normalize_username

__all__ = [
    "normalize_username",
]
