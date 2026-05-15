"""Repository for :class:`~src.core.models.user.User` (``users`` table).

This repository is the single place where SQLAlchemy queries against
``users`` live. It contains no business logic - callers in
:mod:`src.core.services` decide *when* to register a user, ban them or
bump their profile views; this module only knows *how* to express those
operations in SQL.

Conventions used here:

* All methods are ``async``.
* The repository never commits - the surrounding unit of work
  (typically a service) owns transactions.
* :meth:`flush` is issued where the caller is expected to see
  server-side defaults (``registered_at``, ``last_seen_at``, ...) on the
  returned instance.
* ``username`` is stored without a leading ``@``. Lookups are case
  insensitive and accept either ``"user"`` or ``"@user"``.
"""

from __future__ import annotations

from sqlalchemy import func, select

from src.core.models import User
from src.core.repositories.base import BaseRepository


def _normalize_username(username: str) -> str:
    """Strip a single leading ``@`` from a Telegram username, if present.

    Whitespace around the username is also removed because Telegram never
    allows spaces in usernames, so trimming is safe and convenient.

    Args:
        username: Raw username as typed by a user or received from Telegram.

    Returns:
        The username without ``@`` and surrounding whitespace.
    """
    cleaned = username.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    return cleaned


class UserRepository(BaseRepository[User]):
    """Domain-specific repository for Telegram users."""

    async def get_by_id(self, user_id: int) -> User | None:
        """Return a user by Telegram ``user_id`` or ``None`` if not found.

        Args:
            user_id: Telegram user id (matches ``users.id``).
        """
        return await self.session.get(User, user_id)

    async def get_by_username(self, username: str) -> User | None:
        """Look up a user by username, case-insensitively.

        Both ``"alice"`` and ``"@alice"`` resolve to the same row, and the
        match ignores letter case. ``func.lower`` is used on both sides so
        the query works on PostgreSQL and SQLite alike.

        Args:
            username: Username with or without the leading ``@``.

        Returns:
            The matching :class:`User` or ``None``.
        """
        normalized = _normalize_username(username)
        if not normalized:
            return None
        stmt = select(User).where(func.lower(User.username) == normalized.lower())
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def create_user(
        self,
        user_id: int,
        username: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        language_code: str | None = None,
        is_premium: bool = False,
        referrer_id: int | None = None,
    ) -> User:
        """Insert a brand-new user and return the attached instance.

        The username is normalised (leading ``@`` stripped). Server-side
        defaults for ``registered_at``, ``last_seen_at``, ``is_banned`` and
        ``profile_views_count`` are populated by the database; this method
        issues a flush + refresh so the returned object reflects them.

        Args:
            user_id: Telegram user id; becomes the primary key.
            username: Raw username (with or without ``@``); stored without ``@``.
            first_name: First name from Telegram, if any.
            last_name: Last name from Telegram, if any.
            language_code: IETF language tag from Telegram, if any.
            is_premium: Whether the user has Telegram Premium.
            referrer_id: User id of the inviter, for the referral program.

        Returns:
            The freshly-inserted :class:`User` with server defaults applied.
        """
        normalized_username = _normalize_username(username) if username else None
        user = User(
            id=user_id,
            username=normalized_username or None,
            first_name=first_name,
            last_name=last_name,
            language_code=language_code,
            is_premium=is_premium,
            referrer_id=referrer_id,
        )
        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def update_last_seen(self, user_id: int) -> User | None:
        """Stamp ``users.last_seen_at`` to ``now()`` for ``user_id``.

        Args:
            user_id: Telegram user id.

        Returns:
            The refreshed :class:`User` instance, or ``None`` if no such
            user exists.
        """
        user = await self.session.get(User, user_id)
        if user is None:
            return None
        user.last_seen_at = func.now()  # type: ignore[assignment]
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def set_ban(
        self,
        user_id: int,
        banned_by_id: int | None,
        reason: str | None,
    ) -> User | None:
        """Mark a user as banned and record who/why/when.

        Args:
            user_id: Telegram id of the user being banned.
            banned_by_id: Telegram id of the admin issuing the ban,
                or ``None`` for system-issued bans.
            reason: Free-form ban reason.

        Returns:
            The updated :class:`User`, or ``None`` if the user is unknown.
        """
        user = await self.session.get(User, user_id)
        if user is None:
            return None
        user.is_banned = True
        user.banned_at = func.now()  # type: ignore[assignment]
        user.banned_by_id = banned_by_id
        user.ban_reason = reason
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def clear_ban(self, user_id: int) -> User | None:
        """Lift a ban and clear all related ban metadata.

        Args:
            user_id: Telegram user id.

        Returns:
            The updated :class:`User`, or ``None`` if the user is unknown.
        """
        user = await self.session.get(User, user_id)
        if user is None:
            return None
        user.is_banned = False
        user.banned_at = None
        user.banned_by_id = None
        user.ban_reason = None
        await self.session.flush()
        await self.session.refresh(user)
        return user

    async def increment_profile_views(self, user_id: int) -> User | None:
        """Increment ``profile_views_count`` by 1 for ``user_id``.

        The increment is expressed as ``profile_views_count + 1`` at the SQL
        level so it is safe under concurrent updates (no read-then-write).

        Args:
            user_id: Telegram user id.

        Returns:
            The refreshed :class:`User` instance, or ``None`` if no such
            user exists.
        """
        user = await self.session.get(User, user_id)
        if user is None:
            return None
        user.profile_views_count = User.profile_views_count + 1  # type: ignore[assignment]
        await self.session.flush()
        await self.session.refresh(user)
        return user
