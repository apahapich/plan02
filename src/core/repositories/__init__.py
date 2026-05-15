"""Repository layer.

Repositories are the only layer in the project allowed to talk to the
SQLAlchemy session directly. Services consume repositories; handlers
never see them.
"""

from src.core.repositories.base import BaseRepository
from src.core.repositories.user_repo import UserRepository

__all__ = [
    "BaseRepository",
    "UserRepository",
]
