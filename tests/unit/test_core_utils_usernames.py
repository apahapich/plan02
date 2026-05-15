"""Unit tests for :func:`src.core.utils.usernames.normalize_username`.

This is the single source of truth used by both
:class:`~src.core.repositories.user_repo.UserRepository` and
:class:`~src.core.services.user_service.UserService` when massaging
Telegram usernames before storage / lookup. The contract is therefore
worth pinning down explicitly here so a behaviour change anywhere in
the project surfaces as a unit-test failure.
"""

from __future__ import annotations

import pytest

from src.core.utils.usernames import normalize_username


class TestNormalizeUsername:
    def test_none_returns_none(self) -> None:
        assert normalize_username(None) is None

    def test_empty_string_returns_none(self) -> None:
        assert normalize_username("") is None

    def test_whitespace_only_returns_none(self) -> None:
        assert normalize_username("   ") is None

    def test_bare_at_returns_none(self) -> None:
        assert normalize_username("@") is None

    def test_strips_leading_at(self) -> None:
        assert normalize_username("@alice") == "alice"

    def test_strips_surrounding_whitespace(self) -> None:
        assert normalize_username(" alice ") == "alice"

    def test_strips_whitespace_and_at_together(self) -> None:
        assert normalize_username("  @alice  ") == "alice"

    def test_only_strips_one_at(self) -> None:
        assert normalize_username("@@odd") == "@odd"

    def test_keeps_value_without_at(self) -> None:
        assert normalize_username("TestUser") == "TestUser"

    def test_preserves_case(self) -> None:
        # Case-folding is the responsibility of the SQL lookup, not the
        # normaliser - the stored form is whatever the user typed
        # (minus the @ and trim).
        assert normalize_username("@Alice") == "Alice"
        assert normalize_username("@ALICE") == "ALICE"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("@", None),
        ("@alice", "alice"),
        (" alice ", "alice"),
        ("  @alice  ", "alice"),
        ("@@odd", "@odd"),
        ("TestUser", "TestUser"),
    ],
)
def test_normalize_username_matrix(raw: str | None, expected: str | None) -> None:
    assert normalize_username(raw) == expected
