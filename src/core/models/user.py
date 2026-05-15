"""ORM model for the ``users`` table.

The :class:`User` model represents a Telegram user known to the bot.
The primary key is the Telegram ``user_id`` itself (``BIGINT``), not a
synthetic surrogate, which matches the rule from
``docs/02_database_schema.md``.

This module is intentionally free of business logic: it only describes
the persistent shape of a user record. Domain operations (registration,
banning, premium checks, ...) live in :mod:`src.core.services`.
"""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column

from src.db.base import Base


class User(Base):
    """Telegram user known to the bot.

    Attributes:
        id: Telegram ``user_id``. Acts as primary key, no autoincrement.
        username: Optional Telegram ``@username``; may change or be absent.
        first_name: Optional first name from Telegram.
        last_name: Optional last name from Telegram.
        language_code: Optional IETF language tag (for future i18n).
        is_premium: Whether the user has Telegram Premium.
        is_banned: Whether the user is banned in this service.
        banned_at: When the ban was applied, if banned.
        banned_by_id: Admin user id who applied the ban, if any.
        ban_reason: Free-form ban reason.
        subscription_until: Paid-subscription expiration, if any.
        profile_views_count: How many times the profile was opened via the
            profile-info command.
        referrer_id: Inviting user id (referral program).
        registered_at: Timestamp of the first contact.
        last_seen_at: Last activity timestamp (updated by middleware).
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=False,
    )
    username: Mapped[str | None] = mapped_column(Text, nullable=True)
    first_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    language_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    is_premium: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=sa.text("false"),
    )
    is_banned: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        server_default=sa.text("false"),
    )
    banned_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    banned_by_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    ban_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    subscription_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    profile_views_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=sa.text("0"),
    )

    referrer_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )

    __table_args__ = (
        Index("ix_users_username", "username"),
        Index("ix_users_referrer_id", "referrer_id"),
        Index(
            "ix_users_is_banned_last_seen_at",
            "is_banned",
            "last_seen_at",
        ),
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} username={self.username!r}>"
