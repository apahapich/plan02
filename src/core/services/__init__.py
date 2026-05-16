"""Service layer.

Services orchestrate repositories to implement business rules. They
take plain Python data (or pydantic DTOs) and return plain Python data
(or ORM objects / dataclasses) - they do **not** know about aiogram,
HTTP, or any transport. Handlers consume services; repositories are
the only layer below.
"""

from src.core.services.deal_service import (
    AcceptDealResult,
    DealDraftData,
    DealService,
    ExpirePendingDealsResult,
    FinalizeDealResult,
)
from src.core.services.user_service import (
    TelegramUserData,
    UserRegistrationResult,
    UserService,
)

__all__ = [
    "AcceptDealResult",
    "DealDraftData",
    "DealService",
    "ExpirePendingDealsResult",
    "FinalizeDealResult",
    "TelegramUserData",
    "UserRegistrationResult",
    "UserService",
]
