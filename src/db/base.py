"""SQLAlchemy declarative base and shared metadata.

Models from the rest of the project must inherit from :class:`Base` defined
here. The metadata is configured with an explicit ``naming_convention`` so
that Alembic generates stable, predictable names for indexes, unique/check
constraints, foreign keys, and primary keys across migrations.

No ORM models live in this module - only the declarative base and metadata.
"""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION: dict[str, str] = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Base(DeclarativeBase):
    """Declarative base for all ORM models in the project."""

    metadata = metadata
