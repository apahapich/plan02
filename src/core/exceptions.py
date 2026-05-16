"""Domain-level exceptions for the core layer.

Services in :mod:`src.core.services` raise these exceptions instead of
the generic Python ``ValueError`` / ``RuntimeError`` so that callers
(handlers, tests, future web admin) can disambiguate "the user gave us
something invalid" from "the underlying infrastructure broke" purely by
the exception type, without inspecting the message.

Hierarchy:

* :class:`DomainError` - base class for every domain error in the bot.
  Catch this in a top-level handler when you want to convert any
  business-layer failure into a generic error response.
* :class:`DealValidationError` - the inputs to a deal-related operation
  were invalid (bad amount, bad role, terms too short, ...).
* :class:`DealDraftIncompleteError` - finalisation was attempted while
  the in-memory draft still has missing fields. This is a subclass of
  :class:`DealValidationError` because it is, conceptually, a special
  case of "invalid input": the user has not provided every required
  field yet.
* :class:`DealNotFoundError` - a deal lookup by deeplink token (or any
  other domain-level identifier) did not find a row. Distinct from
  :class:`DealValidationError` because the input itself was well-formed
  - the deal just does not exist (or never existed).
* :class:`DealAcceptanceError` - a deal exists but cannot be accepted
  by the prospective partner because of its state (already accepted,
  cancelled, expired, soft-deleted, ...) or because the would-be partner
  is the deal's own creator.

Conventions:

* These exceptions never carry sensitive payloads (no balances, no
  bot tokens, no full message text) - their ``str`` form is safe to log
  and forward to the user via a translation lookup.
* Handlers must not raise these themselves; they should propagate from
  the service layer and be translated to a user-facing message at the
  edge.
"""

from __future__ import annotations


class DomainError(Exception):
    """Base class for every business-layer error in the bot.

    Subclass this for any error that represents an invalid domain state
    or an invalid request from the user. Infrastructure failures
    (database unavailable, network errors, ...) keep raising their own
    library-specific exceptions and are caught separately.
    """


class DealValidationError(DomainError):
    """A deal-related input failed validation.

    Raised from :class:`~src.core.services.deal_service.DealService`
    methods when the caller passes an amount outside the configured
    bounds, an unsupported commission share, terms that are too short
    or too long, and so on.
    """


class DealDraftIncompleteError(DealValidationError):
    """A deal draft was finalised while still missing required fields.

    Raised from
    :meth:`~src.core.services.deal_service.DealService.finalize_creation`
    when the draft does not yet have a creator role, amount, commission
    share, or terms set. This is a subclass of
    :class:`DealValidationError` so that callers that already handle
    the broader "invalid deal input" error keep working.
    """


class DealNotFoundError(DomainError):
    """A deal lookup did not find the requested row.

    Raised from
    :meth:`~src.core.services.deal_service.DealService.accept_deeplink`
    when the deeplink token does not match any existing deal. The token
    itself was well-formed (non-empty string), so this is distinct from
    :class:`DealValidationError`. Handlers translate this into a generic
    "deal not found" message without leaking whether the token was ever
    valid.
    """


class DealAcceptanceError(DomainError):
    """A deal exists but cannot be accepted by the would-be partner.

    Raised from
    :meth:`~src.core.services.deal_service.DealService.accept_deeplink`
    when the deal is not in the ``pending_partner`` state (already
    accepted by someone else, cancelled, expired, completed, disputed),
    has been soft-deleted, has already expired by the wall-clock, or
    when the user clicking the deeplink is the deal's own creator. The
    message is safe to surface to the user via a translated string at
    the handler level.
    """
