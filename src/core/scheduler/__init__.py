"""Scheduler-job package.

This package gathers callables that are designed to be invoked on a
recurring schedule (typically by APScheduler in the bot main entry
point). Each module owns exactly one job function, opens its own
session, runs the relevant service, commits, and returns the result.

The actual APScheduler wiring lives outside this package; importing
:mod:`src.core.scheduler` does not start any background work.
"""

from src.core.scheduler.deal_timeout import expire_pending_deals_job

__all__ = ["expire_pending_deals_job"]
