"""Repository for :class:`~src.core.models.deal.Deal` and
:class:`~src.core.models.deal_event.DealEvent`.

This repository is the single place where SQLAlchemy queries against the
``deals`` and ``deal_events`` tables live. It contains no business
logic; callers in :mod:`src.core.services` decide *when* to create a
deal, accept a partner, mark a deal as completed or expired - this
module only knows *how* to express those operations in SQL.

``deal_events`` is intentionally not exposed via a separate
``DealEventRepository``: it is an append-only child log of a deal and
the only operations the rest of the codebase needs are
:meth:`add_event` and :meth:`list_events`. Keeping them here lets the
deal service open a single transaction that mutates the deal and
appends the matching event row in one place.

Conventions used here (mirrored from
:mod:`src.core.repositories.user_repo`):

* All methods are ``async``.
* The repository never commits - the surrounding unit of work
  (typically a service) owns transactions.
* Mutating methods issue ``flush`` + ``refresh`` so the caller observes
  server-side defaults (``created_at``, ``updated_at``, ``status``
  defaults, ...) on the returned instance.
* The repository never opens or closes the session, never imports
  aiogram, and never falls back to raw SQL: every query is expressed
  through the SQLAlchemy ORM.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select

from src.core.models import Deal, DealCreatorRole, DealEvent, DealStatus
from src.core.repositories.base import BaseRepository

_ACTIVE_DEAL_STATUSES: tuple[DealStatus, ...] = (
    DealStatus.PENDING_PARTNER,
    DealStatus.ACCEPTED,
    DealStatus.IN_PROGRESS,
    DealStatus.DISPUTED,
)
"""Statuses considered "active" for a participant.

Used by :meth:`DealRepository.list_active_for_user`. ``draft`` is
excluded because the wizard keeps drafts in Redis (FSM) and never
persists them with that status. ``completed``, ``cancelled`` and
``expired`` are terminal states and are filtered out of the user-facing
"my active deals" list.
"""


class DealRepository(BaseRepository[Deal]):
    """Domain-specific repository for deals and their event log."""

    async def get_by_id(self, deal_id: uuid.UUID) -> Deal | None:
        """Return a deal by primary key, or ``None`` if not found.

        Args:
            deal_id: UUID primary key of the deal.
        """
        return await self.session.get(Deal, deal_id)

    async def get_by_deeplink_token(self, token: str) -> Deal | None:
        """Return a deal by its unique deeplink token, or ``None``.

        Args:
            token: Value of ``deals.deeplink_token`` (unique).
        """
        stmt = select(Deal).where(Deal.deeplink_token == token)
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def get_by_deeplink_token_for_update(self, token: str) -> Deal | None:
        """Return a deal by deeplink token with a row-level lock.

        The statement is ``SELECT ... FOR UPDATE`` (via
        :meth:`Select.with_for_update`). On PostgreSQL the matched
        ``deals`` row is locked until the surrounding transaction
        commits or rolls back, so two concurrent partners clicking the
        same deeplink cannot both pass the "partner_id IS NULL" check
        in
        :meth:`~src.core.services.deal_service.DealService.accept_deeplink`
        and race to ``UPDATE`` the row - the second waiter sees the
        committed ``partner_id`` from the first transaction and bails
        out with :class:`~src.core.exceptions.DealAcceptanceError`.

        SQLite (used in the unit-test suite) does not implement
        ``SELECT ... FOR UPDATE`` and silently ignores the clause. That
        is acceptable: the lock semantics are a PostgreSQL-only
        production safety net, and the rest of ``accept_deeplink``'s
        invariants are exercised by the existing in-memory tests.

        Args:
            token: Value of ``deals.deeplink_token`` (unique).

        Returns:
            The matching :class:`Deal`, or ``None`` if no such row
            exists.
        """
        stmt = select(Deal).where(Deal.deeplink_token == token).with_for_update()
        result = await self.session.execute(stmt)
        return result.scalars().first()

    async def create_deal(
        self,
        creator_id: int,
        creator_role: DealCreatorRole,
        amount_usdt: Decimal,
        commission_pct: Decimal,
        creator_commission_share: Decimal,
        terms: str,
        deeplink_token: str,
        expires_at: datetime,
        status: DealStatus = DealStatus.PENDING_PARTNER,
    ) -> Deal:
        """Insert a brand-new deal and return the attached instance.

        The caller is responsible for ensuring the referenced
        :class:`~src.core.models.user.User` already exists - the FK from
        ``deals.creator_id`` to ``users.id`` will otherwise fail on
        flush. ``id`` is generated Python-side by the model default
        (``uuid.uuid4``); a ``flush`` + ``refresh`` populates server
        defaults (``created_at``, ``updated_at``, ``commission_pct``,
        ``status``, ``is_deleted``) on the returned instance.

        Args:
            creator_id: Telegram user id of the deal creator.
            creator_role: Whether the creator is the buyer or seller.
            amount_usdt: Total deal amount in USDT (must be > 0).
            commission_pct: Service commission percentage frozen at the
                moment of creation.
            creator_commission_share: Share of the commission paid by
                the creator (in percent).
            terms: Free-form deal terms agreed upon by both sides.
            deeplink_token: Unique token used in the bot deeplink.
            expires_at: When the auto-cancel timer fires.
            status: Initial lifecycle status; defaults to
                ``pending_partner``.

        Returns:
            The freshly-inserted :class:`Deal` with server defaults
            applied.
        """
        deal = Deal(
            creator_id=creator_id,
            creator_role=creator_role,
            amount_usdt=amount_usdt,
            commission_pct=commission_pct,
            creator_commission_share=creator_commission_share,
            terms=terms,
            deeplink_token=deeplink_token,
            expires_at=expires_at,
            status=status,
        )
        self.session.add(deal)
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def set_partner(self, deal_id: uuid.UUID, partner_id: int) -> Deal | None:
        """Assign the partner of a deal.

        Args:
            deal_id: UUID of the deal.
            partner_id: Telegram user id of the partner accepting the
                deeplink.

        Returns:
            The updated :class:`Deal`, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.partner_id = partner_id
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def mark_accepted(
        self,
        deal_id: uuid.UUID,
        partner_id: int,
    ) -> Deal | None:
        """Assign the partner, move to ``accepted`` and stamp ``accepted_at``.

        This is the persistence-side counterpart of the partner
        accepting the deeplink. The repository is intentionally
        side-effect-only - all preconditions
        (deal in ``pending_partner``, partner is not the creator, the
        deal has not expired, ...) are enforced by
        :meth:`~src.core.services.deal_service.DealService.accept_deeplink`
        before this method is called.

        Args:
            deal_id: UUID of the deal being accepted.
            partner_id: Telegram user id of the user who clicked the
                deeplink and accepted the deal.

        Returns:
            The updated :class:`Deal` with ``partner_id``, ``status``
            and ``accepted_at`` populated, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.partner_id = partner_id
        deal.status = DealStatus.ACCEPTED
        deal.accepted_at = func.now()  # type: ignore[assignment]
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def update_status(
        self,
        deal_id: uuid.UUID,
        status: DealStatus,
    ) -> Deal | None:
        """Set the lifecycle status of a deal.

        This is a low-level setter; specialised transitions
        (``mark_cancelled``, ``mark_completed``) also stamp the
        appropriate side-effect timestamps.

        Args:
            deal_id: UUID of the deal.
            status: New status value.

        Returns:
            The updated :class:`Deal`, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.status = status
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def mark_cancelled(
        self,
        deal_id: uuid.UUID,
        reason: str | None = None,
    ) -> Deal | None:
        """Move a deal to ``cancelled`` and stamp ``cancelled_at``.

        Args:
            deal_id: UUID of the deal.
            reason: Optional free-form cancellation reason; stored as-is
                in ``cancellation_reason``.

        Returns:
            The updated :class:`Deal`, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.status = DealStatus.CANCELLED
        deal.cancelled_at = func.now()  # type: ignore[assignment]
        deal.cancellation_reason = reason
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def mark_completed(self, deal_id: uuid.UUID) -> Deal | None:
        """Move a deal to ``completed`` and stamp ``completed_at``.

        Args:
            deal_id: UUID of the deal.

        Returns:
            The updated :class:`Deal`, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.status = DealStatus.COMPLETED
        deal.completed_at = func.now()  # type: ignore[assignment]
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def mark_expired(self, deal_id: uuid.UUID) -> Deal | None:
        """Move a deal to ``expired`` and stamp ``cancelled_at``.

        The ``deals`` table has no dedicated ``expired_at`` column, so
        we re-use ``cancelled_at`` as the generic terminal-state
        timestamp. ``cancellation_reason`` is set to the constant
        ``"expired_waiting_partner"`` so an admin can later distinguish
        a system-issued expiration from an explicit user / arbitrator
        cancellation just by looking at the row, without joining the
        event log. The status itself stays ``EXPIRED`` (not
        ``CANCELLED``) so user-facing lists and analytics keep the
        two cases separate.

        Args:
            deal_id: UUID of the deal.

        Returns:
            The updated :class:`Deal`, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.status = DealStatus.EXPIRED
        deal.cancelled_at = func.now()  # type: ignore[assignment]
        deal.cancellation_reason = "expired_waiting_partner"
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def soft_delete(
        self,
        deal_id: uuid.UUID,
        deleted_by_id: int | None = None,
    ) -> Deal | None:
        """Mark a deal as soft-deleted (no physical row removal).

        ``deals`` is a juridically significant table: rows are never
        physically removed. This method flips ``is_deleted`` and stamps
        ``deleted_at`` / ``deleted_by_id`` so the row keeps the audit
        trail intact.

        Args:
            deal_id: UUID of the deal.
            deleted_by_id: Telegram user id of the admin issuing the
                soft-delete (``None`` for system-issued deletes).

        Returns:
            The updated :class:`Deal`, or ``None`` if no such deal
            exists.
        """
        deal = await self.session.get(Deal, deal_id)
        if deal is None:
            return None
        deal.is_deleted = True
        deal.deleted_at = func.now()  # type: ignore[assignment]
        deal.deleted_by_id = deleted_by_id
        await self.session.flush()
        await self.session.refresh(deal)
        return deal

    async def list_by_creator(
        self,
        creator_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Deal]:
        """Return deals where ``creator_id`` is the creator.

        Soft-deleted rows are excluded. Results are ordered by
        ``created_at`` descending then ``id`` descending so pagination
        remains deterministic even if two deals share a microsecond
        timestamp.

        Args:
            creator_id: Telegram user id of the creator.
            limit: Maximum number of rows to return.
            offset: Number of rows to skip.
        """
        stmt = (
            select(Deal)
            .where(
                Deal.creator_id == creator_id,
                Deal.is_deleted.is_(False),
            )
            .order_by(Deal.created_at.desc(), Deal.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_by_partner(
        self,
        partner_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Deal]:
        """Return deals where ``partner_id`` is the partner.

        Soft-deleted rows are excluded. Results are ordered by
        ``created_at`` descending then ``id`` descending.

        Args:
            partner_id: Telegram user id of the partner.
            limit: Maximum number of rows to return.
            offset: Number of rows to skip.
        """
        stmt = (
            select(Deal)
            .where(
                Deal.partner_id == partner_id,
                Deal.is_deleted.is_(False),
            )
            .order_by(Deal.created_at.desc(), Deal.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_active_for_user(
        self,
        user_id: int,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Deal]:
        """Return active deals where ``user_id`` is creator or partner.

        "Active" means the status is one of ``pending_partner``,
        ``accepted``, ``in_progress`` or ``disputed`` (see
        :data:`_ACTIVE_DEAL_STATUSES`). Terminal statuses
        (``completed``, ``cancelled``, ``expired``) and soft-deleted
        rows are filtered out.

        Args:
            user_id: Telegram user id of the participant.
            limit: Maximum number of rows to return.
            offset: Number of rows to skip.
        """
        stmt = (
            select(Deal)
            .where(
                or_(Deal.creator_id == user_id, Deal.partner_id == user_id),
                Deal.status.in_(_ACTIVE_DEAL_STATUSES),
                Deal.is_deleted.is_(False),
            )
            .order_by(Deal.created_at.desc(), Deal.id.desc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def list_expired_pending(
        self,
        now: datetime,
        limit: int = 100,
    ) -> list[Deal]:
        """Return ``pending_partner`` deals whose ``expires_at <= now``.

        Used by the auto-cancel scheduler to find deals whose
        wait-for-partner timer ran out. Results are ordered by
        ``expires_at`` ascending so the oldest expired deals are
        processed first.

        Args:
            now: Reference timestamp for the comparison; the caller
                should pass a tz-aware UTC datetime.
            limit: Maximum number of rows to return.
        """
        stmt = (
            select(Deal)
            .where(
                Deal.status == DealStatus.PENDING_PARTNER,
                Deal.expires_at <= now,
                Deal.is_deleted.is_(False),
            )
            .order_by(Deal.expires_at.asc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

    async def add_event(
        self,
        deal_id: uuid.UUID,
        event_type: str,
        actor_id: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> DealEvent:
        """Append a new row to ``deal_events`` for ``deal_id``.

        The caller is responsible for ensuring the referenced deal
        exists - the FK from ``deal_events.deal_id`` to ``deals.id``
        will otherwise fail on flush. ``id`` is generated by the
        database (``BIGSERIAL``); a ``flush`` + ``refresh`` populates
        ``id`` and ``created_at`` on the returned instance.

        Args:
            deal_id: UUID of the parent deal.
            event_type: Short string code (``created``, ``accepted``,
                ``cancelled``, ...).
            actor_id: Telegram user id of the actor, or ``None`` for
                system-generated events.
            payload: Optional JSON-serialisable payload (old/new status,
                diff, free-form context).

        Returns:
            The freshly-inserted :class:`DealEvent` with server defaults
            applied.
        """
        event = DealEvent(
            deal_id=deal_id,
            event_type=event_type,
            actor_id=actor_id,
            payload=payload,
        )
        self.session.add(event)
        await self.session.flush()
        await self.session.refresh(event)
        return event

    async def list_events(
        self,
        deal_id: uuid.UUID,
        limit: int = 100,
        offset: int = 0,
    ) -> list[DealEvent]:
        """Return the event log of a deal in chronological order.

        Results are ordered by ``created_at`` ascending then ``id``
        ascending so events recorded in the same microsecond keep their
        insertion order.

        Args:
            deal_id: UUID of the deal whose events are requested.
            limit: Maximum number of rows to return.
            offset: Number of rows to skip.
        """
        stmt = (
            select(DealEvent)
            .where(DealEvent.deal_id == deal_id)
            .order_by(DealEvent.created_at.asc(), DealEvent.id.asc())
            .limit(limit)
            .offset(offset)
        )
        result = await self.session.execute(stmt)
        return list(result.scalars().all())

