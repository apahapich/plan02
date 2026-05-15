"""Helpers for working with Telegram usernames.

Usernames in the project are stored *without* a leading ``@`` and with
no surrounding whitespace. Lookups are case-insensitive (the SQL layer
takes care of that via ``func.lower``), but normalisation of the
*input* string is the same for inserts, updates and queries - so it
lives here as a single source of truth shared by
:class:`~src.core.repositories.user_repo.UserRepository` and
:class:`~src.core.services.user_service.UserService`.
"""

from __future__ import annotations


def normalize_username(username: str | None) -> str | None:
    """Strip a single leading ``@`` and surrounding whitespace.

    The function is conservative: it removes at most one leading ``@``
    so that pathological inputs like ``"@@odd"`` keep their second
    ``@`` (which would never be a valid Telegram username anyway, but
    preserving it makes the normalisation easy to reason about).

    Args:
        username: Raw username typed by a user or received from Telegram.
            ``None`` is accepted and returned as-is.

    Returns:
        The normalised username, or ``None`` if the input was ``None``
        or became empty after trimming.

    Examples:
        >>> normalize_username(None)
        >>> normalize_username("")
        >>> normalize_username("   ")
        >>> normalize_username("@")
        >>> normalize_username("@alice")
        'alice'
        >>> normalize_username(" alice ")
        'alice'
        >>> normalize_username("@@odd")
        '@odd'
    """
    if username is None:
        return None
    cleaned = username.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    return cleaned or None
