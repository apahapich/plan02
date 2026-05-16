"""Scheduler job that auto-expires ``pending_partner`` deals.

This module owns exactly one piece of code: the
:func:`expire_pending_deals_job` function. It is the unit-of-work
wrapper around
:meth:`src.core.services.deal_service.DealService.expire_pending_deals`
that the production scheduler will eventually invoke on a recurring
tick (target: every minute, see ``docs/03_deal_wizard.md`` "Auto-expire").

Boundary rules:

* The job is **not** registered with APScheduler here. Wiring it into
  the bot's lifecycle is a separate subtask in PLAN.md (Phase 1.7
  follow-up); this module only exposes the callable.
* The job knows nothing about aiogram - it is a plain ``async``
  function that opens a session, runs the service, commits, and
  returns the result.
* The job opens / commits / rolls back / closes the session itself,
  because there is no ambient unit of work around a scheduler tick.
  This is the *only* place in :mod:`src.core` allowed to commit; the
  service layer continues to leave transaction boundaries to its
  caller.
* Logging is loguru-based (per ``CLAUDE.md``) and never carries
  user-identifying payloads - we only emit deal counts and uuids.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from loguru import logger

from src.bot.config import get_settings
from src.core.repositories.deal_repo import DealRepository
from src.core.services.deal_service import DealService, ExpirePendingDealsResult
from src.db.session import get_session_factory

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def expire_pending_deals_job(
    session_factory: async_sessionmaker[AsyncSession] | None = None,
    *,
    limit: int = 100,
) -> ExpirePendingDealsResult:
    """Run a single tick of the pending-deal auto-expire scheduler.

    The job:

    1. Resolves a session factory (the caller-supplied one if given,
       otherwise the process-wide :func:`get_session_factory`). Allowing
       an injected factory keeps tests independent of the global one
       built from ``Settings``.
    2. Opens a fresh ``AsyncSession`` from the factory.
    3. Builds a :class:`DealService` whose deal limits / commission
       come from the application :class:`~src.bot.config.Settings`.
       The expiration logic itself does not use those limits, but the
       service constructor requires them, and we deliberately reuse
       the production values so a misconfigured environment fails
       fast on the first tick rather than silently using defaults.
    4. Calls :meth:`DealService.expire_pending_deals` with the
       requested ``limit``.
    5. Commits the session on success, rolls it back on any exception.
    6. Closes the session in a ``finally`` block (mirroring the
       contract of :func:`src.db.session.async_session`).
    7. Logs a one-line summary (``expired_count`` plus the deal ids)
       at ``info`` if anything was expired, ``debug`` otherwise.

    The function deliberately re-raises any exception after
    rolling back so the surrounding scheduler can record the failure
    and back off; we do **not** swallow errors silently.

    Args:
        session_factory: Optional caller-supplied session factory.
            Defaults to :func:`src.db.session.get_session_factory`.
            Tests use the parameter to inject an in-memory SQLite
            factory; production passes ``None`` so the cached
            process-wide factory is used.
        limit: Upper bound on the number of deals processed in this
            tick. Forwarded as-is to
            :meth:`DealService.expire_pending_deals`.

    Returns:
        The :class:`ExpirePendingDealsResult` returned by the service.
        The job re-emits the value so the caller (a scheduler hook,
        a test, ...) can observe how many deals were expired in this
        tick without re-querying the database.

    Raises:
        Exception: Any exception raised by the session factory, the
            repository, the service, or :meth:`AsyncSession.commit`.
            The session is rolled back before the exception
            propagates, so partial work never lands in the database.
    """
    factory = session_factory if session_factory is not None else get_session_factory()
    settings = get_settings()

    session = factory()
    try:
        deal_repo = DealRepository(session)
        service = DealService(
            deal_repo,
            commission_pct=settings.commission_pct,
            min_deal_amount_usdt=settings.min_deal_amount_usdt,
            max_deal_amount_usdt=settings.max_deal_amount_usdt,
            deal_timeout_minutes=settings.deal_timeout_minutes,
        )
        result = await service.expire_pending_deals(limit=limit)
        await session.commit()
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()

    if result.expired_count:
        logger.info(
            "expire_pending_deals_job: expired {count} deal(s); ids={ids}",
            count=result.expired_count,
            ids=[str(deal_id) for deal_id in result.deal_ids],
        )
    else:
        logger.debug("expire_pending_deals_job: nothing to expire on this tick")

    return result


__all__ = ["expire_pending_deals_job"]
