"""ORM models package.

Importing this package is the canonical way to register every model in
``Base.metadata`` so that Alembic's ``--autogenerate`` and any
``Base.metadata.create_all()`` call see the full schema.

Whenever a new ORM model is added to the project, import it here so it
becomes part of ``Base.metadata`` simply by importing
:mod:`src.core.models`.
"""

from src.core.models.deal import Deal, DealCreatorRole, DealStatus
from src.core.models.deal_event import DealEvent
from src.core.models.user import User
from src.core.models.wallet import Wallet

__all__ = [
    "Deal",
    "DealCreatorRole",
    "DealEvent",
    "DealStatus",
    "User",
    "Wallet",
]
