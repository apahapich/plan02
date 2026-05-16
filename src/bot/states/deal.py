"""FSM states and draft DTO for the deal-creation wizard.

This module defines:

* :class:`DealCreation` -- the aiogram ``StatesGroup`` that drives the
  5-step deal-creation flow (role / amount / commission share / terms /
  preview).  After the user confirms on the preview step the service
  persists the deal, FSM state is cleared, and no extra "final" state
  is needed.

* :class:`DealDraftState` -- a plain :mod:`dataclasses` DTO whose fields
  hold the wizard answers as serialisable strings/ints.  FSM storage
  (Redis or in-memory) serialises values to JSON, so :class:`Decimal` and
  :class:`~src.core.models.DealCreatorRole` are stored as strings and
  re-hydrated to their proper types inside :meth:`DealDraftState.to_service_draft`.

Boundary rule: this module imports from ``aiogram`` (for
:class:`StatesGroup` / :class:`State`) and from ``src.core`` (for the
DTOs / enums).  The rest of ``src.core`` must **not** import from
``src.bot``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from aiogram.fsm.state import State, StatesGroup

from src.core.exceptions import DealValidationError
from src.core.models import DealCreatorRole
from src.core.services.deal_service import DealDraftData


class DealCreation(StatesGroup):
    """FSM states for the 5-step deal-creation wizard.

    Each state corresponds to one wizard screen (step N/6 in the UX
    copy).  There is no ``final`` state: after the user confirms the
    preview the handler calls :meth:`~src.core.services.DealService.finalize_creation`,
    then clears FSM state entirely.
    """

    waiting_role = State()
    waiting_amount = State()
    waiting_commission_share = State()
    waiting_terms = State()
    preview = State()


@dataclass
class DealDraftState:
    """Serialisable mirror of :class:`~src.core.services.deal_service.DealDraftData`.

    FSM storage (Redis or in-memory) round-trips values through JSON, so
    :class:`Decimal` and :class:`~src.core.models.DealCreatorRole` are
    stored here as plain strings.  The conversion back to typed values
    happens in :meth:`to_service_draft`, which raises
    :class:`~src.core.exceptions.DealValidationError` on any invalid
    stored value so the handler can surface a meaningful error rather than
    an unhandled ``ValueError``.

    Attributes:
        creator_id: Telegram user id of the wizard initiator.
        creator_role: ``"buyer"`` or ``"seller"`` (or ``None`` before
            step 1 is answered).
        amount_usdt: Decimal-as-string USDT amount (or ``None``).
        creator_commission_share: Decimal-as-string commission share in
            percent (or ``None``).
        terms: Free-form deal terms text (or ``None``).
    """

    creator_id: int
    creator_role: str | None = None
    amount_usdt: str | None = None
    creator_commission_share: str | None = None
    terms: str | None = None

    def to_fsm_data(self) -> dict[str, str | int | None]:
        """Serialise this draft to a flat dict suitable for FSM storage.

        Returns:
            A dictionary whose values are strings, ints, or ``None``
            -- all types that survive a JSON round-trip unchanged.
        """
        return {
            "creator_id": self.creator_id,
            "creator_role": self.creator_role,
            "amount_usdt": self.amount_usdt,
            "creator_commission_share": self.creator_commission_share,
            "terms": self.terms,
        }

    @classmethod
    def from_fsm_data(cls, data: Mapping[str, Any]) -> DealDraftState:
        """Reconstruct a :class:`DealDraftState` from raw FSM storage data.

        Args:
            data: The dict returned by ``state.get_data()`` (or any
                equivalent mapping).

        Returns:
            A :class:`DealDraftState` with all available fields populated.

        Raises:
            DealValidationError: If ``creator_id`` is absent or is not
                an integer.
        """
        raw_id = data.get("creator_id")
        if not isinstance(raw_id, int) or isinstance(raw_id, bool):
            raise DealValidationError(
                "FSM data is missing a valid creator_id (expected int)"
            )
        return cls(
            creator_id=raw_id,
            creator_role=data.get("creator_role") or None,
            amount_usdt=data.get("amount_usdt") or None,
            creator_commission_share=data.get("creator_commission_share") or None,
            terms=data.get("terms") or None,
        )

    def to_service_draft(self) -> DealDraftData:
        """Convert this serialisable draft to the typed service DTO.

        Parses ``creator_role`` into :class:`~src.core.models.DealCreatorRole`,
        ``amount_usdt`` and ``creator_commission_share`` into
        :class:`~decimal.Decimal`, and passes ``terms`` through as-is.

        Returns:
            A :class:`~src.core.services.deal_service.DealDraftData`
            with every non-``None`` field converted to its proper type.

        Raises:
            DealValidationError: If ``creator_id`` is not a positive int,
                ``creator_role`` is not a valid :class:`DealCreatorRole`
                value, or either Decimal field cannot be parsed.
        """
        if not isinstance(self.creator_id, int) or isinstance(self.creator_id, bool):
            raise DealValidationError("creator_id must be an int")

        creator_role: DealCreatorRole | None = None
        if self.creator_role is not None:
            try:
                creator_role = DealCreatorRole(self.creator_role)
            except ValueError as exc:
                raise DealValidationError(
                    f"Invalid creator_role value: {self.creator_role!r}. "
                    "Expected 'buyer' or 'seller'."
                ) from exc

        amount_usdt: Decimal | None = None
        if self.amount_usdt is not None:
            try:
                parsed = Decimal(self.amount_usdt)
            except InvalidOperation as exc:
                raise DealValidationError(
                    f"Cannot parse amount_usdt as Decimal: {self.amount_usdt!r}"
                ) from exc
            if not parsed.is_finite():
                raise DealValidationError(
                    f"amount_usdt must be a finite number, got: {self.amount_usdt!r}"
                )
            amount_usdt = parsed

        creator_commission_share: Decimal | None = None
        if self.creator_commission_share is not None:
            try:
                parsed_share = Decimal(self.creator_commission_share)
            except InvalidOperation as exc:
                raise DealValidationError(
                    f"Cannot parse creator_commission_share as Decimal: "
                    f"{self.creator_commission_share!r}"
                ) from exc
            if not parsed_share.is_finite():
                raise DealValidationError(
                    f"creator_commission_share must be a finite number, "
                    f"got: {self.creator_commission_share!r}"
                )
            creator_commission_share = parsed_share

        return DealDraftData(
            creator_id=self.creator_id,
            creator_role=creator_role,
            amount_usdt=amount_usdt,
            creator_commission_share=creator_commission_share,
            terms=self.terms,
        )
