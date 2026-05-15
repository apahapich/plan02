"""Generic asynchronous repository base class.

This module defines :class:`BaseRepository`, a thin generic wrapper around
an :class:`AsyncSession` that concrete repositories inherit from. It is
intentionally minimal:

* It does **not** create, commit or close the session - those are the
  responsibilities of the calling unit of work (typically a service or
  a middleware-level dependency).
* It does **not** carry any business logic; concrete subclasses add
  domain-specific query methods (for example :class:`UserRepository`).
* It does **not** know anything about aiogram or Telegram.

The class is generic in the ORM model via :data:`ModelT`. The model is
discovered automatically from the ``BaseRepository[Model]`` parameterisation,
so subclasses don't have to repeat themselves:

    class UserRepository(BaseRepository[User]):
        ...

This matches the pattern documented in ``docs/01_architecture.md`` and the
rules in ``CLAUDE.md``: handlers -> services -> repositories -> DB, where
repositories are the only layer allowed to touch SQLAlchemy session APIs.
"""

from __future__ import annotations

from typing import Any, Generic, TypeVar, get_args, get_origin

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    """Generic asynchronous repository over a single ORM model.

    The concrete model type is taken from the ``BaseRepository[Model]``
    parameterisation in the subclass declaration. If a subclass forgets
    to parameterise the base class, the :attr:`model` attribute must be
    set explicitly as a class attribute.

    Example:
        >>> class UserRepository(BaseRepository[User]):
        ...     async def get_by_username(self, username: str) -> User | None:
        ...         ...

    Attributes:
        session: The :class:`AsyncSession` to operate on. The repository
            never opens, commits or closes this session - callers control
            the unit of work.
        model: The ORM class managed by this repository. Resolved from the
            generic parameter at class definition time.
    """

    model: type[ModelT]

    def __init_subclass__(cls, **kwargs: Any) -> None:
        """Resolve :attr:`model` from the ``BaseRepository[Model]`` generic.

        We walk the class's ``__orig_bases__`` looking for a parameterised
        ``BaseRepository[X]`` and pick ``X`` as the managed model. This lets
        subclasses just write ``class FooRepository(BaseRepository[Foo])``
        without redeclaring ``model = Foo``.
        """
        super().__init_subclass__(**kwargs)
        if "model" in cls.__dict__:
            return
        for base in getattr(cls, "__orig_bases__", ()):
            if get_origin(base) is None:
                continue
            args = get_args(base)
            if not args:
                continue
            candidate = args[0]
            if isinstance(candidate, type) and issubclass(candidate, Base):
                cls.model = candidate
                return

    def __init__(self, session: AsyncSession) -> None:
        """Bind the repository to an externally-managed async session.

        Args:
            session: An :class:`AsyncSession` whose lifecycle (open / commit
                / rollback / close) is owned by the caller.
        """
        self.session = session

    async def get_by_id(self, id_: Any) -> ModelT | None:
        """Return a single instance by primary key or ``None`` if absent.

        Args:
            id_: Primary-key value (e.g. Telegram ``user_id``).

        Returns:
            The matching ORM instance, or ``None`` if no row exists.
        """
        return await self.session.get(self.model, id_)

    async def add(self, instance: ModelT) -> ModelT:
        """Stage an instance for insertion in the current session.

        The instance is added to the session but **not** committed; the
        caller is responsible for committing the unit of work. Call
        :meth:`flush` if the database-generated columns must be populated
        before commit.

        Args:
            instance: A transient ORM instance.

        Returns:
            The same instance, now attached to the session.
        """
        self.session.add(instance)
        return instance

    async def delete(self, instance: ModelT) -> None:
        """Physically delete an instance from the session.

        This is a hard delete - for tables that require legal-grade
        audit trails (deals, transactions, reputation entries, ...)
        the concrete repository must override this method with a
        soft-delete implementation (``is_deleted = True`` etc.).

        Args:
            instance: An ORM instance attached to the session.
        """
        await self.session.delete(instance)

    async def flush(self) -> None:
        """Flush pending changes to the database without committing."""
        await self.session.flush()

    async def refresh(self, instance: ModelT) -> None:
        """Refresh ``instance`` from the database in-place.

        Useful right after an insert/update to pick up server-side defaults
        (``server_default``, ``onupdate``, computed columns, ...).

        Args:
            instance: An attached ORM instance.
        """
        await self.session.refresh(instance)

    async def list_all(self, limit: int = 100, offset: int = 0) -> list[ModelT]:
        """Return a page of rows ordered by the model's primary key.

        Results are sorted by every column of the primary key (in declaration
        order) so that pagination via ``limit`` / ``offset`` is deterministic
        across calls. Without an explicit ``ORDER BY``, PostgreSQL and other
        engines are free to return rows in any order, which can produce
        overlapping or missing pages.

        This is intentionally simple and is meant for admin/debug paths.
        Production listings should use a dedicated, filterable method on a
        concrete repository with its own ordering.

        Args:
            limit: Maximum number of rows to return. Must be >= 0.
            offset: Number of rows to skip. Must be >= 0.

        Returns:
            A list (possibly empty) of ORM instances, ordered by primary key.
        """
        stmt = select(self.model)
        pk_columns = self.model.__mapper__.primary_key
        if pk_columns:
            stmt = stmt.order_by(*pk_columns)
        stmt = stmt.limit(limit).offset(offset)
        result = await self.session.execute(stmt)
        return list(result.scalars().all())
