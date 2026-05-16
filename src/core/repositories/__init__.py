"""Repository layer.

Repositories are the only layer in the project allowed to talk to the
SQLAlchemy session directly. Services consume repositories; handlers
never see them.
"""

from src.core.repositories.base import BaseRepository
from src.core.repositories.deal_repo import DealRepository
from src.core.repositories.user_repo import UserRepository
from src.core.repositories.wallet_repo import WalletRepository

__all__ = [
    "BaseRepository",
    "DealRepository",
    "UserRepository",
    "WalletRepository",
]
