"""Business logic for the deal-creation and acceptance flow.

The :class:`DealService` implements steps 1-5 of the wizard described in
``docs/03_deal_wizard.md`` (role / amount / commission share / terms /
finalise) and the "partner clicks the deeplink and accepts" branch of
the same document. It does so without any knowledge of aiogram, FSM
storage, or the underlying transport - the Telegram-facing handlers
introduced in a later subtask call into this service exactly the same
way a future web admin or a CLI script would.

Boundary rules (mirrored from
:mod:`src.core.services.user_service` and ``CLAUDE.md``):

* The service knows **nothing** about aiogram, ``Bot`` or
  ``CallbackQuery``.
* The service owns no session: it talks to the database exclusively
  through :class:`~src.core.repositories.deal_repo.DealRepository`,
  which was constructed by the caller against an externally-managed
  :class:`AsyncSession`.
* The service never commits / rollbacks / closes - the caller's unit
  of work owns the transaction boundary. Tests rely on this property to
  verify that ``rollback`` after :meth:`finalize_creation` or
  :meth:`accept_deeplink` undoes the deal mutation and its event row
  together.
* The service never writes raw SQL - the repository is the only layer
  allowed to express SQL.

Money rules (from ``CLAUDE.md`` "Money" section):

* ``Decimal`` everywhere; ``float`` inputs are explicitly rejected so a
  caller cannot silently lose precision by passing ``0.1``.
* ``amount_usdt`` is normalised to exactly 8 fractional digits to match
  the ``NUMERIC(20, 8)`` column. Inputs with more than 8 fractional
  digits raise :class:`DealValidationError` rather than being silently
  rounded.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from src.core.exceptions import (
    DealAcceptanceError,
    DealDraftIncompleteError,
    DealNotFoundError,
    DealValidationError,
)
from src.core.models import Deal, DealCreatorRole, DealEvent, DealStatus
from src.core.repositories.deal_repo import DealRepository

_MIN_TERMS_LENGTH = 30
"""Minimum length of the terms text after stripping surrounding whitespace.

Matches ``docs/03_deal_wizard.md`` step 4/6, which mandates a 30-char
minimum so the empty / barely-filled-in template cannot be passed off
as real terms.
"""

_MAX_TERMS_LENGTH = 4000
"""Maximum length of the terms text after stripping surrounding whitespace."""

_MAX_AMOUNT_DECIMAL_PLACES = 8
"""Maximum fractional digits accepted by :meth:`DealService.set_amount`.

Matches the ``NUMERIC(20, 8)`` column type in the ``deals`` table.
"""

_AMOUNT_QUANTUM = Decimal("0.00000001")
"""Quantum used to normalise ``amount_usdt`` to exactly 8 decimals."""

_ALLOWED_COMMISSION_SHARES: tuple[Decimal, ...] = (
    Decimal("0"),
    Decimal("25"),
    Decimal("50"),
    Decimal("75"),
    Decimal("100"),
)
"""The five commission-share values the wizard accepts (in percent)."""

_COMMISSION_SHARE_QUANTUM = Decimal("0.01")
"""Quantum used to normalise ``creator_commission_share`` to 2 decimals."""

_DEEPLINK_TOKEN_NBYTES = 32
"""Number of random bytes fed to :func:`secrets.token_urlsafe`.

Matches ``docs/03_deal_wizard.md`` step 5, which prescribes
``secrets.token_urlsafe(32)``. 32 bytes (~256 bits of entropy) make the
token infeasible to guess; the resulting URL-safe string is longer than
the previous 16-byte variant (~43 chars instead of ~22), which is fine
for a Telegram deeplink and worth the extra security margin.
"""


@dataclass(slots=True)
class DealDraftData:
    """In-memory draft of a deal under construction.

    The wizard accumulates user input across several steps; this DTO is
    the value-object form of that draft. It is intentionally a plain
    dataclass with optional fields because each step fills in exactly
    one of them.

    The service treats drafts as immutable from the caller's point of
    view: every ``set_*`` method returns a new (or refreshed) draft
    rather than mutating in place, so callers may safely keep a copy of
    the previous step's draft if they need to undo.

    Attributes:
        creator_id: Telegram user id of the wizard user. Populated by
            :meth:`DealService.start_creation` and never reset later.
        creator_role: Whether the creator is the buyer or the seller.
            ``None`` until step 1/6 of the wizard is answered.
        amount_usdt: Total deal amount in USDT, ``NUMERIC(20, 8)``-shaped
            ``Decimal``. ``None`` until step 2/6 is answered.
        creator_commission_share: Percent of the service commission paid
            by the creator (one of 0 / 25 / 50 / 75 / 100). ``None``
            until step 3/6 is answered.
        terms: Free-form deal terms agreed upon by both sides. ``None``
            until step 4/6 is answered.
    """

    creator_id: int
    creator_role: DealCreatorRole | None = None
    amount_usdt: Decimal | None = None
    creator_commission_share: Decimal | None = None
    terms: str | None = None


@dataclass(slots=True)
class FinalizeDealResult:
    """Outcome of :meth:`DealService.finalize_creation`.

    Attributes:
        deal: The freshly-inserted :class:`~src.core.models.deal.Deal`,
            attached to the caller's session and refreshed so server
            defaults (``status``, ``created_at``, ``updated_at``) are
            visible.
        event: The matching ``created`` row in
            :class:`~src.core.models.deal_event.DealEvent`, also flushed
            and refreshed.
        deeplink_token: Convenience copy of ``deal.deeplink_token`` so
            the caller can format the user-facing
            ``/start deal_<token>`` URL without dereferencing the ORM
            instance.
    """

    deal: Deal
    event: DealEvent
    deeplink_token: str


@dataclass(slots=True)
class AcceptDealResult:
    """Outcome of :meth:`DealService.accept_deeplink`.

    Attributes:
        deal: The deal after the acceptance, refreshed so the new
            ``status`` (``accepted``), ``partner_id`` and
            ``accepted_at`` are visible on the returned instance.
        event: The matching ``partner_joined`` row in
            :class:`~src.core.models.deal_event.DealEvent`. The event
            row is created in the same unit of work as the status
            change, so a caller-level rollback removes both atomically.
    """

    deal: Deal
    event: DealEvent


@dataclass(slots=True)
class ExpirePendingDealsResult:
    """Outcome of :meth:`DealService.expire_pending_deals`.

    Attributes:
        expired_count: Number of deals whose status was actually moved
            from ``pending_partner`` to ``expired`` in this call. ``0``
            when no deal is past its ``expires_at`` yet.
        deal_ids: UUIDs of the expired deals, in the same order as the
            repository returned them (i.e. oldest ``expires_at``
            first). Provided so the caller can later send notifications
            or schedule follow-up jobs without re-querying the
            database.
    """

    expired_count: int
    deal_ids: list[uuid.UUID] = field(default_factory=list)


class DealService:
    """Coordinate the deal-creation wizard's business rules.

    The service is intentionally stateless. Construct one per request /
    per unit of work with an already-constructed
    :class:`DealRepository` bound to the caller's session, and inject
    the limits / commission as plain values so tests can exercise the
    boundaries without touching :mod:`src.bot.config`.
    """

    def __init__(
        self,
        deal_repo: DealRepository,
        *,
        commission_pct: Decimal,
        min_deal_amount_usdt: Decimal,
        max_deal_amount_usdt: Decimal,
        deal_timeout_minutes: int,
    ) -> None:
        """Bind the service to its repository and limits.

        Args:
            deal_repo: Repository over the ``deals`` and ``deal_events``
                tables. The caller is expected to share a single
                session between any repositories handed to this and any
                other services in the same unit of work.
            commission_pct: Service commission percentage frozen on
                every deal at creation time (e.g. ``Decimal("3.00")``).
            min_deal_amount_usdt: Inclusive lower bound for
                :meth:`set_amount`. Must be strictly positive.
            max_deal_amount_usdt: Inclusive upper bound for
                :meth:`set_amount`. Must be ``>= min_deal_amount_usdt``.
            deal_timeout_minutes: How many minutes after creation the
                deal expires if the partner does not accept. Stamped
                into ``deals.expires_at`` by :meth:`finalize_creation`.
        """
        self._deal_repo = deal_repo
        self._commission_pct = commission_pct
        self._min_deal_amount_usdt = min_deal_amount_usdt
        self._max_deal_amount_usdt = max_deal_amount_usdt
        self._deal_timeout_minutes = deal_timeout_minutes

    def start_creation(self, creator_id: int) -> DealDraftData:
        """Open a fresh deal draft for ``creator_id``.

        This is a pure in-memory operation: nothing is written to the
        database, no token is generated yet. The wizard will fill in
        the rest of the fields step-by-step before
        :meth:`finalize_creation` is invoked.

        Args:
            creator_id: Telegram user id of the wizard user. Must be a
                positive integer (Telegram ids are positive ``BIGINT``
                values; bot ids are also positive).

        Returns:
            A new :class:`DealDraftData` with only ``creator_id`` set.

        Raises:
            DealValidationError: If ``creator_id`` is not strictly
                positive.
        """
        if not isinstance(creator_id, int) or isinstance(creator_id, bool):
            raise DealValidationError("creator_id must be an int")
        if creator_id <= 0:
            raise DealValidationError("creator_id must be a positive integer")
        return DealDraftData(creator_id=creator_id)

    def set_role(
        self,
        draft: DealDraftData,
        role: DealCreatorRole,
    ) -> DealDraftData:
        """Record the creator's role in the deal.

        Args:
            draft: The current draft.
            role: Either ``DealCreatorRole.BUYER`` or
                ``DealCreatorRole.SELLER``. Strings ``"buyer"`` /
                ``"seller"`` are NOT accepted - convert them to the
                enum at the caller (the handler) so the service stays
                type-safe.

        Returns:
            A new :class:`DealDraftData` with ``creator_role`` set.

        Raises:
            DealValidationError: If ``role`` is not a
                :class:`DealCreatorRole` member.
        """
        if not isinstance(role, DealCreatorRole):
            raise DealValidationError("role must be a DealCreatorRole member (buyer or seller)")
        return replace(draft, creator_role=role)

    def set_amount(
        self,
        draft: DealDraftData,
        amount: Decimal | str | int,
    ) -> DealDraftData:
        """Record the deal amount in USDT.

        The amount is converted via ``Decimal(str(amount))`` so that
        a string input like ``"25.5"`` round-trips to ``Decimal("25.5")``
        without going through binary ``float`` (which would silently
        lose precision on values like ``0.1``). ``float`` inputs are
        explicitly rejected to make sure callers do not accidentally
        bypass that guarantee.

        After validation, the value is normalised to exactly 8
        fractional digits via :meth:`Decimal.quantize` so it lines up
        with the ``NUMERIC(20, 8)`` column type. Inputs that already
        carry more than 8 fractional digits are rejected rather than
        silently truncated.

        Args:
            draft: The current draft.
            amount: Decimal, integer or numeric string. Must lie in
                ``[min_deal_amount_usdt, max_deal_amount_usdt]`` and
                carry no more than 8 fractional digits.

        Returns:
            A new :class:`DealDraftData` with ``amount_usdt`` set.

        Raises:
            DealValidationError: If ``amount`` is a ``float``, cannot be
                parsed as a number, is non-positive, lies outside the
                configured bounds, or carries more than 8 fractional
                digits.
        """
        if isinstance(amount, bool) or isinstance(amount, float):
            raise DealValidationError(
                "amount must be Decimal, str, or int (float is rejected to preserve precision)"
            )
        if not isinstance(amount, (Decimal, str, int)):
            raise DealValidationError("amount must be Decimal, str, or int")

        try:
            value = Decimal(str(amount))
        except (InvalidOperation, ValueError) as exc:
            raise DealValidationError(f"amount {amount!r} is not a valid number") from exc

        if not value.is_finite():
            raise DealValidationError("amount must be a finite number")
        if value <= 0:
            raise DealValidationError("amount must be strictly positive")
        if value < self._min_deal_amount_usdt:
            raise DealValidationError(f"amount must be at least {self._min_deal_amount_usdt} USDT")
        if value > self._max_deal_amount_usdt:
            raise DealValidationError(f"amount must be at most {self._max_deal_amount_usdt} USDT")

        exponent = value.as_tuple().exponent
        if not isinstance(exponent, int):
            raise DealValidationError("amount must be a finite number")
        decimal_places = -exponent if exponent < 0 else 0
        if decimal_places > _MAX_AMOUNT_DECIMAL_PLACES:
            raise DealValidationError("amount must have at most 8 decimal places")

        normalised = value.quantize(_AMOUNT_QUANTUM)
        return replace(draft, amount_usdt=normalised)

    def set_commission_share(
        self,
        draft: DealDraftData,
        creator_commission_share: Decimal | int | str,
    ) -> DealDraftData:
        """Record the share of the commission paid by the creator.

        Only the five values the wizard exposes via the keyboard are
        accepted: 0, 25, 50, 75, 100 (in percent). Anything else - in
        particular ``10``, ``33``, ``101`` or negative numbers - is
        rejected.

        Args:
            draft: The current draft.
            creator_commission_share: One of 0 / 25 / 50 / 75 / 100,
                given as :class:`Decimal`, ``int`` or numeric ``str``.
                ``float`` is rejected for the same reason as in
                :meth:`set_amount`.

        Returns:
            A new :class:`DealDraftData` with
            ``creator_commission_share`` stored as a :class:`Decimal`
            with two fractional digits.

        Raises:
            DealValidationError: If the value is not one of the five
                allowed percentages.
        """
        if isinstance(creator_commission_share, bool) or isinstance(
            creator_commission_share, float
        ):
            raise DealValidationError("creator_commission_share must be Decimal, int, or str")
        if not isinstance(creator_commission_share, (Decimal, int, str)):
            raise DealValidationError("creator_commission_share must be Decimal, int, or str")

        try:
            value = Decimal(str(creator_commission_share))
        except (InvalidOperation, ValueError) as exc:
            raise DealValidationError(
                f"creator_commission_share {creator_commission_share!r} is not a valid number"
            ) from exc

        if not value.is_finite():
            raise DealValidationError("creator_commission_share must be finite")

        if not any(value == allowed for allowed in _ALLOWED_COMMISSION_SHARES):
            raise DealValidationError("creator_commission_share must be one of 0, 25, 50, 75, 100")

        normalised = value.quantize(_COMMISSION_SHARE_QUANTUM)
        return replace(draft, creator_commission_share=normalised)

    def set_terms(self, draft: DealDraftData, terms: str) -> DealDraftData:
        """Record the agreed-upon deal terms.

        The text is stripped of surrounding whitespace before length
        validation - empty templates and whitespace-only inputs are
        therefore rejected as too short.

        Args:
            draft: The current draft.
            terms: Free-form deal terms entered by the user.

        Returns:
            A new :class:`DealDraftData` with the stripped ``terms``.

        Raises:
            DealValidationError: If ``terms`` is not a string, is
                shorter than 30 characters after stripping, or longer
                than 4000 characters.
        """
        if not isinstance(terms, str):
            raise DealValidationError("terms must be a string")
        stripped = terms.strip()
        if len(stripped) < _MIN_TERMS_LENGTH:
            raise DealValidationError(f"terms must be at least {_MIN_TERMS_LENGTH} characters long")
        if len(stripped) > _MAX_TERMS_LENGTH:
            raise DealValidationError(f"terms must be at most {_MAX_TERMS_LENGTH} characters long")
        return replace(draft, terms=stripped)

    async def finalize_creation(
        self,
        draft: DealDraftData,
    ) -> FinalizeDealResult:
        """Persist a completed draft as a ``pending_partner`` deal.

        Steps performed:

        1. Verify the draft has every required field set; raise
           :class:`DealDraftIncompleteError` otherwise.
        2. Generate a fresh, URL-safe deeplink token via
           :meth:`_generate_deeplink_token`.
        3. Compute ``expires_at = now(UTC) + deal_timeout_minutes``.
        4. Insert the deal via
           :meth:`DealRepository.create_deal` with the configured
           commission percentage frozen in.
        5. Append a ``created`` row to ``deal_events`` with a payload
           that captures the public deal terms (amount, role, share)
           for the audit log.

        The service does **not** commit; the caller's unit of work
        owns the transaction boundary, and a rollback after this method
        rolls back both the deal and the event together.

        Args:
            draft: A draft produced by :meth:`start_creation` and
                fully populated by ``set_*`` methods.

        Returns:
            A :class:`FinalizeDealResult` with the inserted
            :class:`Deal`, the matching ``created`` :class:`DealEvent`,
            and the deeplink token.

        Raises:
            DealDraftIncompleteError: If any of ``creator_role``,
                ``amount_usdt``, ``creator_commission_share`` or
                ``terms`` is still ``None``.
        """
        creator_role = draft.creator_role
        amount_usdt = draft.amount_usdt
        creator_commission_share = draft.creator_commission_share
        terms = draft.terms

        if draft.creator_id <= 0:
            raise DealDraftIncompleteError("draft is missing creator_id")
        if creator_role is None:
            raise DealDraftIncompleteError("draft is missing creator_role")
        if amount_usdt is None:
            raise DealDraftIncompleteError("draft is missing amount_usdt")
        if creator_commission_share is None:
            raise DealDraftIncompleteError("draft is missing creator_commission_share")
        if terms is None:
            raise DealDraftIncompleteError("draft is missing terms")

        deeplink_token = self._generate_deeplink_token()
        expires_at = datetime.now(UTC) + timedelta(minutes=self._deal_timeout_minutes)

        deal = await self._deal_repo.create_deal(
            creator_id=draft.creator_id,
            creator_role=creator_role,
            amount_usdt=amount_usdt,
            commission_pct=self._commission_pct,
            creator_commission_share=creator_commission_share,
            terms=terms,
            deeplink_token=deeplink_token,
            expires_at=expires_at,
        )

        payload: dict[str, Any] = {
            "amount_usdt": str(amount_usdt),
            "creator_role": creator_role.value,
            "creator_commission_share": str(creator_commission_share),
        }
        event = await self._deal_repo.add_event(
            deal_id=deal.id,
            event_type="created",
            actor_id=draft.creator_id,
            payload=payload,
        )

        return FinalizeDealResult(
            deal=deal,
            event=event,
            deeplink_token=deeplink_token,
        )

    async def accept_deeplink(
        self,
        token: str,
        partner_id: int,
        *,
        now: datetime | None = None,
    ) -> AcceptDealResult:
        """Accept a ``pending_partner`` deal on behalf of ``partner_id``.

        Implements the "partner clicks the deeplink and confirms"
        branch of ``docs/03_deal_wizard.md``. The method enforces every
        precondition the wizard prescribes before mutating any rows:

        * The token must be a non-empty string after stripping
          whitespace.
        * ``partner_id`` must be a strictly positive ``int`` (``bool``
          is rejected because ``bool`` is technically an ``int`` in
          Python and would otherwise pass the type check).
        * A deal must exist for the token, and not be soft-deleted.
        * The deal must currently be in
          :class:`~src.core.models.deal.DealStatus.PENDING_PARTNER` and
          not yet have a partner assigned (``partner_id IS NULL``).
        * The would-be partner must not be the deal's own creator.
        * The deal must not have expired by ``now`` (default:
          :func:`datetime.now(UTC) <datetime.datetime.now>`).

        Once every check passes, the deal is moved to ``accepted`` via
        :meth:`DealRepository.mark_accepted` and a ``partner_joined``
        event is appended. The service does **not** commit; the
        caller's unit of work owns the transaction boundary so a
        rollback after this method undoes both the status change and
        the event row.

        Concurrency: the initial lookup uses
        :meth:`DealRepository.get_by_deeplink_token_for_update`, which
        issues ``SELECT ... FOR UPDATE`` and locks the matched
        ``deals`` row until the caller commits or rolls back. This
        closes the race window between two partners who click the same
        deeplink simultaneously: the second waiter is blocked until the
        first transaction commits, then re-reads the (now updated)
        ``partner_id`` and bails out with
        :class:`~src.core.exceptions.DealAcceptanceError` instead of
        silently overwriting the first acceptance. The lock is a
        PostgreSQL-only safety net; SQLite (used in unit tests) ignores
        the clause, which is fine because the tests do not exercise
        true concurrency.

        SQLite quirk: ``Deal.expires_at`` is declared with
        ``timezone=True``, but SQLite stores ``DateTime`` values as
        naive strings, so :attr:`Deal.expires_at` may come back without
        ``tzinfo`` in tests. When that happens, we re-attach ``UTC`` to
        the value before comparing it against the (always tz-aware)
        ``now`` to avoid a ``TypeError`` from comparing naive and
        aware datetimes. PostgreSQL returns tz-aware values and is
        unaffected.

        Args:
            token: The unique deeplink token, as it appears in
                ``/start deal_<token>``. Leading and trailing
                whitespace is stripped before lookup.
            partner_id: Telegram user id of the user who clicked the
                deeplink.
            now: Reference timestamp for the expiration check. Defaults
                to :func:`datetime.now(UTC) <datetime.datetime.now>`.
                Passing an explicit value lets tests pin the wall clock
                without monkey-patching :mod:`datetime`.

        Returns:
            An :class:`AcceptDealResult` with the now-``accepted`` deal
            and the matching ``partner_joined`` event.

        Raises:
            DealValidationError: If ``token`` is empty after stripping
                or ``partner_id`` is not a strictly positive ``int``.
            DealNotFoundError: If no deal exists for ``token``.
            DealAcceptanceError: If the deal cannot be accepted because
                of its state (soft-deleted, wrong status, already has a
                partner), because ``partner_id`` is the creator, or
                because the deal has already expired.
        """
        if not isinstance(token, str):
            raise DealValidationError("token must be a string")
        token = token.strip()
        if not token:
            raise DealValidationError("token must not be empty")

        if not isinstance(partner_id, int) or isinstance(partner_id, bool):
            raise DealValidationError("partner_id must be an int")
        if partner_id <= 0:
            raise DealValidationError("partner_id must be a positive integer")

        deal = await self._deal_repo.get_by_deeplink_token_for_update(token)
        if deal is None:
            raise DealNotFoundError("deal with the given deeplink token was not found")

        if deal.is_deleted:
            raise DealAcceptanceError("deal has been deleted and cannot be accepted")
        if deal.status != DealStatus.PENDING_PARTNER:
            raise DealAcceptanceError("deal is not waiting for a partner and cannot be accepted")
        if deal.partner_id is not None:
            raise DealAcceptanceError("deal already has a partner")
        if partner_id == deal.creator_id:
            raise DealAcceptanceError("creator cannot accept their own deal")

        reference_now = now if now is not None else datetime.now(UTC)
        expires_at = deal.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=UTC)
        if expires_at <= reference_now:
            raise DealAcceptanceError("deal has expired and cannot be accepted")

        updated_deal = await self._deal_repo.mark_accepted(deal.id, partner_id)
        if updated_deal is None:
            raise DealNotFoundError("deal disappeared between lookup and acceptance")

        payload: dict[str, Any] = {
            "partner_id": partner_id,
            "old_status": DealStatus.PENDING_PARTNER.value,
            "new_status": DealStatus.ACCEPTED.value,
        }
        event = await self._deal_repo.add_event(
            deal_id=updated_deal.id,
            event_type="partner_joined",
            actor_id=partner_id,
            payload=payload,
        )

        return AcceptDealResult(deal=updated_deal, event=event)

    async def expire_pending_deals(
        self,
        now: datetime | None = None,
        limit: int = 100,
    ) -> ExpirePendingDealsResult:
        """Expire ``pending_partner`` deals whose ``expires_at <= now``.

        This is the persistence-side counterpart of the auto-cancel
        timer described in ``docs/03_deal_wizard.md`` "Auto-expire":
        deals whose partner-acceptance window ran out are moved from
        ``pending_partner`` to ``expired``, and an ``expired`` row is
        appended to ``deal_events`` for each one so the audit log stays
        consistent with the new status.

        The method:

        1. Looks up at most ``limit`` candidates via
           :meth:`DealRepository.list_expired_pending`. The repository
           query already filters out non-pending statuses
           (``accepted`` / ``in_progress`` / ``completed`` /
           ``cancelled`` / ``expired`` / ``disputed``) and soft-deleted
           rows, so no extra guard is needed at the service level.
        2. For each candidate, calls
           :meth:`DealRepository.mark_expired` (which sets
           ``status = expired``, ``cancelled_at = now()`` and
           ``cancellation_reason = "expired_waiting_partner"``).
        3. Appends a system-issued ``expired`` event with
           ``actor_id=None`` and a payload that captures the
           ``old_status`` / ``new_status`` transition plus a stable
           ``"reason": "partner_timeout"`` marker, so admins can later
           tell apart auto-expirations from other ``expired`` events
           without reading the deal row.

        The service does **not** commit; the caller's unit of work
        (typically the scheduler job in
        :mod:`src.core.scheduler.deal_timeout`) owns the transaction
        boundary and a rollback after this method undoes the entire
        batch atomically.

        Args:
            now: Reference timestamp for the comparison. Defaults to
                :func:`datetime.now(UTC) <datetime.datetime.now>` so
                callers may pass an explicit value in tests without
                monkey-patching :mod:`datetime`.
            limit: Upper bound on the number of deals processed in a
                single call. Mirrors the repository default and acts
                as a safety valve so a backlog cannot stall the
                scheduler tick.

        Returns:
            An :class:`ExpirePendingDealsResult` carrying the number
            of expired deals and their ids. Returns
            ``ExpirePendingDealsResult(expired_count=0, deal_ids=[])``
            when nothing is past its ``expires_at`` yet.
        """
        reference_now = now if now is not None else datetime.now(UTC)
        candidates = await self._deal_repo.list_expired_pending(reference_now, limit=limit)
        if not candidates:
            return ExpirePendingDealsResult(expired_count=0, deal_ids=[])

        expired_ids: list[uuid.UUID] = []
        for deal in candidates:
            updated = await self._deal_repo.mark_expired(deal.id)
            if updated is None:
                continue
            payload: dict[str, Any] = {
                "old_status": DealStatus.PENDING_PARTNER.value,
                "new_status": DealStatus.EXPIRED.value,
                "reason": "partner_timeout",
            }
            await self._deal_repo.add_event(
                deal_id=updated.id,
                event_type="expired",
                actor_id=None,
                payload=payload,
            )
            expired_ids.append(updated.id)

        return ExpirePendingDealsResult(
            expired_count=len(expired_ids),
            deal_ids=expired_ids,
        )

    @staticmethod
    def _generate_deeplink_token() -> str:
        """Return a fresh, URL-safe deeplink token.

        Uses :func:`secrets.token_urlsafe` (cryptographically secure,
        sourced from the OS RNG) instead of ``random.random``, and
        encodes 32 random bytes (~256 bits of entropy) per
        ``docs/03_deal_wizard.md``. The resulting token is longer than
        a 16-byte variant but well within Telegram's deeplink limits.
        The token never includes the user id - it must stay opaque to
        the partner who clicks the link.
        """
        return secrets.token_urlsafe(_DEEPLINK_TOKEN_NBYTES)
