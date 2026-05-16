"""Unit tests for src/bot/states/deal.py.

Covers:
- DealCreation state membership
- DealDraftState.to_fsm_data serialisation
- DealDraftState.from_fsm_data deserialisation
- Roundtrip to_fsm_data -> from_fsm_data
- to_service_draft type conversions
- Error cases: missing creator_id, invalid role, invalid decimal
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from src.bot.states.deal import DealCreation, DealDraftState
from src.core.exceptions import DealValidationError
from src.core.models import DealCreatorRole
from src.core.services.deal_service import DealDraftData

# ---------------------------------------------------------------------------
# DealCreation states
# ---------------------------------------------------------------------------


class TestDealCreationStates:
    """Verify all required wizard states exist on DealCreation."""

    def test_waiting_role_exists(self) -> None:
        assert hasattr(DealCreation, "waiting_role")

    def test_waiting_amount_exists(self) -> None:
        assert hasattr(DealCreation, "waiting_amount")

    def test_waiting_commission_share_exists(self) -> None:
        assert hasattr(DealCreation, "waiting_commission_share")

    def test_waiting_terms_exists(self) -> None:
        assert hasattr(DealCreation, "waiting_terms")

    def test_preview_exists(self) -> None:
        assert hasattr(DealCreation, "preview")

    def test_no_final_state(self) -> None:
        """There must be no 'final' state -- FSM is cleared after confirm."""
        assert not hasattr(DealCreation, "final")

    def test_all_states_are_state_objects(self) -> None:
        from aiogram.fsm.state import State

        for attr in ("waiting_role", "waiting_amount", "waiting_commission_share",
                     "waiting_terms", "preview"):
            assert isinstance(getattr(DealCreation, attr), State), (
                f"DealCreation.{attr} should be a State instance"
            )


# ---------------------------------------------------------------------------
# DealDraftState.to_fsm_data
# ---------------------------------------------------------------------------


class TestToFsmData:
    """to_fsm_data() must produce a flat dict with string/int/None values."""

    def test_all_none_fields(self) -> None:
        draft = DealDraftState(creator_id=42)
        data = draft.to_fsm_data()
        assert data["creator_id"] == 42
        assert data["creator_role"] is None
        assert data["amount_usdt"] is None
        assert data["creator_commission_share"] is None
        assert data["terms"] is None

    def test_populated_fields_are_strings(self) -> None:
        draft = DealDraftState(
            creator_id=7,
            creator_role="buyer",
            amount_usdt="10.00000000",
            creator_commission_share="50.00",
            terms="some terms text here",
        )
        data = draft.to_fsm_data()
        assert data["creator_id"] == 7
        assert data["creator_role"] == "buyer"
        assert data["amount_usdt"] == "10.00000000"
        assert data["creator_commission_share"] == "50.00"
        assert data["terms"] == "some terms text here"

    def test_returns_dict(self) -> None:
        draft = DealDraftState(creator_id=1)
        assert isinstance(draft.to_fsm_data(), dict)


# ---------------------------------------------------------------------------
# DealDraftState.from_fsm_data
# ---------------------------------------------------------------------------


class TestFromFsmData:
    """from_fsm_data() must reconstruct the draft from raw storage data."""

    def test_minimal_data(self) -> None:
        result = DealDraftState.from_fsm_data({"creator_id": 99})
        assert result.creator_id == 99
        assert result.creator_role is None
        assert result.amount_usdt is None
        assert result.creator_commission_share is None
        assert result.terms is None

    def test_full_data(self) -> None:
        raw = {
            "creator_id": 5,
            "creator_role": "seller",
            "amount_usdt": "250.00000000",
            "creator_commission_share": "25.00",
            "terms": "detailed terms go here",
        }
        result = DealDraftState.from_fsm_data(raw)
        assert result.creator_id == 5
        assert result.creator_role == "seller"
        assert result.amount_usdt == "250.00000000"
        assert result.creator_commission_share == "25.00"
        assert result.terms == "detailed terms go here"

    def test_missing_creator_id_raises(self) -> None:
        with pytest.raises(DealValidationError):
            DealDraftState.from_fsm_data({})

    def test_string_creator_id_raises(self) -> None:
        with pytest.raises(DealValidationError):
            DealDraftState.from_fsm_data({"creator_id": "not-an-int"})

    def test_none_creator_id_raises(self) -> None:
        with pytest.raises(DealValidationError):
            DealDraftState.from_fsm_data({"creator_id": None})

    def test_bool_creator_id_raises(self) -> None:
        """bool is a subclass of int -- must still be rejected."""
        with pytest.raises(DealValidationError):
            DealDraftState.from_fsm_data({"creator_id": True})

    def test_empty_string_fields_become_none(self) -> None:
        raw = {
            "creator_id": 3,
            "creator_role": "",
            "amount_usdt": "",
            "creator_commission_share": "",
            "terms": "",
        }
        result = DealDraftState.from_fsm_data(raw)
        assert result.creator_role is None
        assert result.amount_usdt is None
        assert result.creator_commission_share is None
        assert result.terms is None


# ---------------------------------------------------------------------------
# Roundtrip
# ---------------------------------------------------------------------------


class TestRoundtrip:
    """to_fsm_data() -> from_fsm_data() must preserve all values."""

    def test_roundtrip_full(self) -> None:
        original = DealDraftState(
            creator_id=123,
            creator_role="buyer",
            amount_usdt="10.00000000",
            creator_commission_share="50.00",
            terms="Terms for the roundtrip test.",
        )
        restored = DealDraftState.from_fsm_data(original.to_fsm_data())
        assert restored.creator_id == original.creator_id
        assert restored.creator_role == original.creator_role
        assert restored.amount_usdt == original.amount_usdt
        assert restored.creator_commission_share == original.creator_commission_share
        assert restored.terms == original.terms

    def test_roundtrip_partial(self) -> None:
        original = DealDraftState(creator_id=7, creator_role="seller")
        restored = DealDraftState.from_fsm_data(original.to_fsm_data())
        assert restored.creator_id == 7
        assert restored.creator_role == "seller"
        assert restored.amount_usdt is None


# ---------------------------------------------------------------------------
# DealDraftState.to_service_draft
# ---------------------------------------------------------------------------


class TestToServiceDraft:
    """to_service_draft() must convert stored strings to typed core DTO fields."""

    def test_buyer_role_converted(self) -> None:
        draft = DealDraftState(creator_id=1, creator_role="buyer")
        result = draft.to_service_draft()
        assert isinstance(result, DealDraftData)
        assert result.creator_role == DealCreatorRole.BUYER

    def test_seller_role_converted(self) -> None:
        draft = DealDraftState(creator_id=1, creator_role="seller")
        result = draft.to_service_draft()
        assert result.creator_role == DealCreatorRole.SELLER

    def test_amount_usdt_converted_to_decimal(self) -> None:
        draft = DealDraftState(creator_id=1, amount_usdt="10.00000000")
        result = draft.to_service_draft()
        assert result.amount_usdt == Decimal("10.00000000")
        assert isinstance(result.amount_usdt, Decimal)

    def test_commission_share_converted_to_decimal(self) -> None:
        draft = DealDraftState(creator_id=1, creator_commission_share="50.00")
        result = draft.to_service_draft()
        assert result.creator_commission_share == Decimal("50.00")
        assert isinstance(result.creator_commission_share, Decimal)

    def test_terms_passed_through(self) -> None:
        draft = DealDraftState(creator_id=1, terms="Some agreed terms here.")
        result = draft.to_service_draft()
        assert result.terms == "Some agreed terms here."

    def test_all_none_fields_preserved(self) -> None:
        draft = DealDraftState(creator_id=42)
        result = draft.to_service_draft()
        assert result.creator_id == 42
        assert result.creator_role is None
        assert result.amount_usdt is None
        assert result.creator_commission_share is None
        assert result.terms is None

    def test_full_conversion(self) -> None:
        draft = DealDraftState(
            creator_id=55,
            creator_role="buyer",
            amount_usdt="100.00000000",
            creator_commission_share="75.00",
            terms="Full conversion test terms.",
        )
        result = draft.to_service_draft()
        assert result.creator_id == 55
        assert result.creator_role == DealCreatorRole.BUYER
        assert result.amount_usdt == Decimal("100.00000000")
        assert result.creator_commission_share == Decimal("75.00")
        assert result.terms == "Full conversion test terms."


# ---------------------------------------------------------------------------
# Error cases in to_service_draft
# ---------------------------------------------------------------------------


class TestToServiceDraftErrors:
    """to_service_draft() must raise DealValidationError on bad stored data."""

    def test_bool_creator_id_raises(self) -> None:
        draft = DealDraftState(creator_id=True)  # type: ignore[arg-type]
        with pytest.raises(DealValidationError):
            draft.to_service_draft()

    def test_invalid_creator_role_raises(self) -> None:
        draft = DealDraftState(creator_id=1, creator_role="admin")
        with pytest.raises(DealValidationError, match="Invalid creator_role"):
            draft.to_service_draft()

    def test_garbage_creator_role_raises(self) -> None:
        draft = DealDraftState(creator_id=1, creator_role="not-a-role")
        with pytest.raises(DealValidationError):
            draft.to_service_draft()

    def test_invalid_amount_usdt_raises(self) -> None:
        draft = DealDraftState(creator_id=1, amount_usdt="abc")
        with pytest.raises(DealValidationError, match="amount_usdt"):
            draft.to_service_draft()

    def test_invalid_commission_share_raises(self) -> None:
        draft = DealDraftState(creator_id=1, creator_commission_share="fifty")
        with pytest.raises(DealValidationError, match="creator_commission_share"):
            draft.to_service_draft()

    def test_nan_amount_raises(self) -> None:
        draft = DealDraftState(creator_id=1, amount_usdt="NaN")
        with pytest.raises(DealValidationError):
            draft.to_service_draft()

    def test_inf_commission_raises(self) -> None:
        draft = DealDraftState(creator_id=1, creator_commission_share="Inf")
        with pytest.raises(DealValidationError):
            draft.to_service_draft()
