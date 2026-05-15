"""Unit tests for src/db/base.py."""

from sqlalchemy import MetaData

from src.db.base import NAMING_CONVENTION, Base


class TestBase:
    def test_base_has_metadata(self) -> None:
        assert isinstance(Base.metadata, MetaData)

    def test_metadata_naming_convention_present(self) -> None:
        nc = Base.metadata.naming_convention
        assert nc is not None
        assert len(nc) > 0

    def test_metadata_naming_convention_has_all_keys(self) -> None:
        nc = Base.metadata.naming_convention
        for key in ("ix", "uq", "ck", "fk", "pk"):
            assert key in nc, f"Missing naming convention key: {key!r}"

    def test_naming_convention_module_export_matches_metadata(self) -> None:
        for key, value in NAMING_CONVENTION.items():
            assert Base.metadata.naming_convention[key] == value

    def test_metadata_starts_empty(self) -> None:
        """Phase 0.3: no models are registered yet."""
        assert Base.metadata.tables == {}
