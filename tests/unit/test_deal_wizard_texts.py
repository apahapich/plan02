"""Unit tests for the deal-wizard texts in src/bot/texts/ru.py.

Covers:

* Every wizard-related constant exists and is a non-empty ``str``.
* :data:`DEAL_PREVIEW` accepts the four placeholders the spec mandates:
  ``role``, ``amount``, ``commission_share``, ``terms``.
* :data:`DEAL_CREATED` accepts the three placeholders the spec mandates:
  ``deal_id``, ``deeplink``, ``expires_minutes``.
* The error strings have no leftover format placeholders that a future
  handler might accidentally try to ``str.format`` against.
* ``src.bot.texts`` re-exports every wizard constant at the package level
  so handlers may ``from src.bot.texts import DEAL_PREVIEW`` directly
  without poking the language-specific submodule.

Tests stay ASCII-only by asserting on placeholder mechanics and on
length / format-roundtrip behaviour rather than on Cyrillic substrings.
"""

from __future__ import annotations

import string

from src.bot.texts import ru as ru_texts
from src.bot.texts.ru import (
    DEAL_CANCELLED,
    DEAL_CREATED,
    DEAL_ERROR_GENERIC,
    DEAL_ERROR_INCOMPLETE,
    DEAL_ERROR_INVALID_AMOUNT,
    DEAL_ERROR_INVALID_TERMS,
    DEAL_PREVIEW,
    DEAL_STEP_AMOUNT,
    DEAL_STEP_COMMISSION,
    DEAL_STEP_ROLE,
    DEAL_STEP_TERMS,
)

_REQUIRED_NAMES = (
    "DEAL_CANCELLED",
    "DEAL_STEP_ROLE",
    "DEAL_STEP_AMOUNT",
    "DEAL_STEP_COMMISSION",
    "DEAL_STEP_TERMS",
    "DEAL_PREVIEW",
    "DEAL_CREATED",
    "DEAL_ERROR_INVALID_AMOUNT",
    "DEAL_ERROR_INVALID_TERMS",
    "DEAL_ERROR_INCOMPLETE",
    "DEAL_ERROR_GENERIC",
)


def _placeholder_names(template: str) -> set[str]:
    """Return the set of named placeholders in a ``str.format`` template."""
    formatter = string.Formatter()
    return {
        field_name
        for _literal, field_name, _spec, _conv in formatter.parse(template)
        if field_name
    }


# ---------------------------------------------------------------------------
# Constant presence and basic shape
# ---------------------------------------------------------------------------


class TestConstantsExist:
    """Every required wizard text constant must be defined and non-empty."""

    def test_all_required_names_present_in_module(self) -> None:
        for name in _REQUIRED_NAMES:
            assert hasattr(ru_texts, name), f"{name} missing from src.bot.texts.ru"

    def test_all_required_names_are_strings(self) -> None:
        for name in _REQUIRED_NAMES:
            value = getattr(ru_texts, name)
            assert isinstance(value, str), f"{name} must be a str, got {type(value)!r}"

    def test_all_required_names_are_non_empty(self) -> None:
        for name in _REQUIRED_NAMES:
            value = getattr(ru_texts, name)
            assert value.strip(), f"{name} must be non-empty after stripping"


# ---------------------------------------------------------------------------
# Placeholder contracts
# ---------------------------------------------------------------------------


class TestDealPreviewPlaceholders:
    """DEAL_PREVIEW must expose role / amount / commission_share / terms."""

    def test_has_role_placeholder(self) -> None:
        assert "role" in _placeholder_names(DEAL_PREVIEW)

    def test_has_amount_placeholder(self) -> None:
        assert "amount" in _placeholder_names(DEAL_PREVIEW)

    def test_has_commission_share_placeholder(self) -> None:
        assert "commission_share" in _placeholder_names(DEAL_PREVIEW)

    def test_has_terms_placeholder(self) -> None:
        assert "terms" in _placeholder_names(DEAL_PREVIEW)

    def test_format_with_required_kwargs(self) -> None:
        """Formatting with the four spec placeholders must succeed."""
        formatted = DEAL_PREVIEW.format(
            role="buyer-role",
            amount="100.00000000",
            commission_share="50",
            terms="some-terms-here",
        )
        assert "buyer-role" in formatted
        assert "100.00000000" in formatted
        assert "50" in formatted
        assert "some-terms-here" in formatted

    def test_format_with_extra_kwargs_is_safe(self) -> None:
        """Passing extra kwargs must not raise (forward-compat for handlers)."""
        DEAL_PREVIEW.format(
            role="r",
            amount="1",
            commission_share="0",
            terms="t",
            unused_extra="ignored",
        )


class TestDealCreatedPlaceholders:
    """DEAL_CREATED must expose deal_id / deeplink / expires_minutes."""

    def test_has_deal_id_placeholder(self) -> None:
        assert "deal_id" in _placeholder_names(DEAL_CREATED)

    def test_has_deeplink_placeholder(self) -> None:
        assert "deeplink" in _placeholder_names(DEAL_CREATED)

    def test_has_expires_minutes_placeholder(self) -> None:
        assert "expires_minutes" in _placeholder_names(DEAL_CREATED)

    def test_format_with_required_kwargs(self) -> None:
        """Formatting with the three spec placeholders must succeed."""
        formatted = DEAL_CREATED.format(
            deal_id="deal-id-token-123",
            deeplink="https://t.me/test_bot?start=deal_abc",
            expires_minutes=15,
        )
        assert "deal-id-token-123" in formatted
        assert "https://t.me/test_bot?start=deal_abc" in formatted
        assert "15" in formatted

    def test_format_with_int_expires_minutes(self) -> None:
        """expires_minutes must accept an int without TypeError."""
        formatted = DEAL_CREATED.format(
            deal_id="d",
            deeplink="https://t.me/x?start=deal_y",
            expires_minutes=15,
        )
        assert "15" in formatted


# ---------------------------------------------------------------------------
# No accidental placeholders in static-only texts
# ---------------------------------------------------------------------------


class TestStaticTextsHaveNoPlaceholders:
    """Static-only constants must not carry leftover format placeholders.

    A stray ``{name}`` would crash ``str.format`` if handlers ever choose
    to run all wizard texts through the same formatter helper. We assert
    here so future edits do not silently introduce that footgun.
    """

    def test_deal_cancelled_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_CANCELLED) == set()

    def test_deal_step_role_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_STEP_ROLE) == set()

    def test_deal_step_amount_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_STEP_AMOUNT) == set()

    def test_deal_step_commission_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_STEP_COMMISSION) == set()

    def test_deal_step_terms_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_STEP_TERMS) == set()

    def test_deal_error_invalid_amount_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_ERROR_INVALID_AMOUNT) == set()

    def test_deal_error_invalid_terms_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_ERROR_INVALID_TERMS) == set()

    def test_deal_error_incomplete_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_ERROR_INCOMPLETE) == set()

    def test_deal_error_generic_no_placeholders(self) -> None:
        assert _placeholder_names(DEAL_ERROR_GENERIC) == set()


# ---------------------------------------------------------------------------
# __all__ contract
# ---------------------------------------------------------------------------


class TestAllExport:
    """``__all__`` in :mod:`src.bot.texts.ru` exports the wizard constants."""

    def test_all_required_names_in_dunder_all(self) -> None:
        assert hasattr(ru_texts, "__all__")
        exported = set(ru_texts.__all__)
        for name in _REQUIRED_NAMES:
            assert name in exported, f"{name} missing from ru.__all__"


# ---------------------------------------------------------------------------
# Package-level re-exports
# ---------------------------------------------------------------------------


class TestPackageLevelReExport:
    """``src.bot.texts`` must re-export every wizard text constant.

    Future handlers should be able to write ``from src.bot.texts import
    DEAL_PREVIEW`` without poking the language-specific submodule
    directly. The package keeps the existing ``START_WELCOME`` /
    ``QUICK_MENU_TITLE`` re-exports intact at the same time.
    """

    def test_all_required_names_present_on_package(self) -> None:
        from src.bot import texts as texts_pkg

        for name in _REQUIRED_NAMES:
            assert hasattr(texts_pkg, name), (
                f"{name} missing from src.bot.texts package-level re-exports"
            )

    def test_package_values_match_ru_values(self) -> None:
        """Re-exports must equal the originals defined in ``ru``."""
        from src.bot import texts as texts_pkg

        for name in _REQUIRED_NAMES:
            assert getattr(texts_pkg, name) == getattr(ru_texts, name), (
                f"src.bot.texts.{name} diverged from src.bot.texts.ru.{name}"
            )

    def test_legacy_exports_preserved(self) -> None:
        """The pre-existing ``START_WELCOME`` / ``QUICK_MENU_TITLE`` survive."""
        from src.bot import texts as texts_pkg

        assert hasattr(texts_pkg, "START_WELCOME")
        assert hasattr(texts_pkg, "QUICK_MENU_TITLE")
        assert texts_pkg.START_WELCOME == ru_texts.START_WELCOME
        assert texts_pkg.QUICK_MENU_TITLE == ru_texts.QUICK_MENU_TITLE

    def test_all_required_names_in_package_dunder_all(self) -> None:
        """The package ``__all__`` lists every wizard constant plus legacy."""
        from src.bot import texts as texts_pkg

        assert hasattr(texts_pkg, "__all__")
        exported = set(texts_pkg.__all__)
        for name in _REQUIRED_NAMES:
            assert name in exported, (
                f"{name} missing from src.bot.texts.__all__"
            )
        assert "START_WELCOME" in exported
        assert "QUICK_MENU_TITLE" in exported

    def test_direct_from_import_works(self) -> None:
        """``from src.bot.texts import DEAL_PREVIEW`` (etc.) succeeds."""
        from src.bot.texts import (
            DEAL_CANCELLED as pkg_cancelled,
        )
        from src.bot.texts import (
            DEAL_CREATED as pkg_created,
        )
        from src.bot.texts import (
            DEAL_ERROR_GENERIC as pkg_err_generic,
        )
        from src.bot.texts import (
            DEAL_ERROR_INCOMPLETE as pkg_err_incomplete,
        )
        from src.bot.texts import (
            DEAL_ERROR_INVALID_AMOUNT as pkg_err_amount,
        )
        from src.bot.texts import (
            DEAL_ERROR_INVALID_TERMS as pkg_err_terms,
        )
        from src.bot.texts import (
            DEAL_PREVIEW as pkg_preview,
        )
        from src.bot.texts import (
            DEAL_STEP_AMOUNT as pkg_step_amount,
        )
        from src.bot.texts import (
            DEAL_STEP_COMMISSION as pkg_step_commission,
        )
        from src.bot.texts import (
            DEAL_STEP_ROLE as pkg_step_role,
        )
        from src.bot.texts import (
            DEAL_STEP_TERMS as pkg_step_terms,
        )

        for value in (
            pkg_cancelled,
            pkg_created,
            pkg_err_generic,
            pkg_err_incomplete,
            pkg_err_amount,
            pkg_err_terms,
            pkg_preview,
            pkg_step_amount,
            pkg_step_commission,
            pkg_step_role,
            pkg_step_terms,
        ):
            assert isinstance(value, str)
            assert value.strip(), "re-exported text must be non-empty"
