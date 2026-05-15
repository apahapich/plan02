"""User registration service.

The :class:`UserService` glues together :class:`UserRepository` and
:class:`WalletRepository` to perform the single most common write that
the bot does on every interaction: "make sure this Telegram user exists,
refresh their public-facing fields, and make sure they have a wallet".
Both reads and writes are funneled through the repositories - the
service never touches :class:`AsyncSession` directly.

Boundary rules (see ``CLAUDE.md`` and ``docs/01_architecture.md``):

* The service knows **nothing** about aiogram. The Telegram update is
  unwrapped into the plain :class:`TelegramUserData` DTO at the handler
  / middleware layer and passed in here.
* The service owns no session: it gets the session via its
  repositories, which were themselves constructed with an externally
  managed :class:`AsyncSession`.
* The service does not commit / rollback / close - that is the unit of
  work owner's responsibility (a middleware, a CLI script, a test).
* The service performs no money arithmetic. Wallets are created with a
  zero balance via :meth:`WalletRepository.create_wallet`; balance
  changes will live in a future ``WalletService``.
"""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func

from src.core.models import User, Wallet
from src.core.repositories.user_repo import UserRepository
from src.core.repositories.wallet_repo import WalletRepository


def _normalize_username(value: str | None) -> str | None:
    """Strip a single leading ``@`` and outer whitespace.

    Mirrors the normalisation done inside
    :class:`~src.core.repositories.user_repo.UserRepository` so that
    updates to an existing user produce exactly the same on-disk form as
    inserts. Returns ``None`` if the result is empty.
    """
    if value is None:
        return None
    cleaned = value.strip()
    if cleaned.startswith("@"):
        cleaned = cleaned[1:]
    return cleaned or None


class TelegramUserData(BaseModel):
    """Inbound DTO with the bare minimum needed to register / refresh a user.

    Only Telegram-sourced fields live here; anything the bot computes
    itself (``is_banned``, ``profile_views_count``, ...) is intentionally
    absent. The handler / middleware layer is responsible for filling
    this DTO out of an aiogram ``User`` object.
    """

    model_config = ConfigDict(frozen=True)

    user_id: int = Field(..., gt=0, description="Telegram user id (BIGINT).")
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    language_code: str | None = None
    is_premium: bool = False
    referrer_id: int | None = None

    @model_validator(mode="after")
    def _referrer_must_differ_from_self(self) -> TelegramUserData:
        if self.referrer_id is not None and self.referrer_id == self.user_id:
            raise ValueError("referrer_id must differ from user_id")
        return self


@dataclass(slots=True)
class UserRegistrationResult:
    """Outcome of :meth:`UserService.register_or_update_user`.

    Attributes:
        user: The persisted (or refreshed) :class:`User`.
        wallet: The persisted (or freshly created) :class:`Wallet`.
        is_new_user: ``True`` if the user did not previously exist.
        is_new_wallet: ``True`` if the wallet did not previously exist.
            A user may exist without a wallet (e.g. legacy rows or
            partially-rolled-back transactions), so the two flags are
            tracked independently.
    """

    user: User
    wallet: Wallet
    is_new_user: bool
    is_new_wallet: bool


class UserService:
    """Coordinate user + wallet bootstrap for an incoming Telegram update.

    The service is intentionally stateless. Construct one per request
    (or per unit of work) with already-constructed repositories that
    share the same :class:`AsyncSession`.
    """

    def __init__(
        self,
        user_repo: UserRepository,
        wallet_repo: WalletRepository,
    ) -> None:
        """Bind the service to its repositories.

        Args:
            user_repo: Repository over the ``users`` table.
            wallet_repo: Repository over the ``wallets`` table.
        """
        self._user_repo = user_repo
        self._wallet_repo = wallet_repo

    async def register_or_update_user(
        self,
        data: TelegramUserData,
    ) -> UserRegistrationResult:
        """Idempotently register a Telegram user and ensure they have a wallet.

        Behaviour:

        * If the user does not exist, insert them with every field from
          ``data`` (including ``referrer_id``); ``is_new_user`` becomes
          ``True``.
        * If the user already exists, overwrite the mutable
          Telegram-sourced fields (``username``, ``first_name``,
          ``last_name``, ``language_code``, ``is_premium``) and bump
          ``last_seen_at`` to ``now()``. ``referrer_id`` is **never**
          overwritten - the inviter is recorded once at first contact.
        * After the user record is settled, look up the wallet. If
          missing, create a zero-balance wallet; ``is_new_wallet``
          becomes ``True``.

        No commit is issued. The caller's unit of work owns the
        transaction boundary.

        Args:
            data: Validated DTO with Telegram-sourced fields.

        Returns:
            A :class:`UserRegistrationResult` describing what happened.
        """
        user = await self._user_repo.get_by_id(data.user_id)
        is_new_user = user is None

        if user is None:
            user = await self._user_repo.create_user(
                user_id=data.user_id,
                username=data.username,
                first_name=data.first_name,
                last_name=data.last_name,
                language_code=data.language_code,
                is_premium=data.is_premium,
                referrer_id=data.referrer_id,
            )
        else:
            user.username = _normalize_username(data.username)
            user.first_name = data.first_name
            user.last_name = data.last_name
            user.language_code = data.language_code
            user.is_premium = data.is_premium
            user.last_seen_at = func.now()  # type: ignore[assignment]
            await self._user_repo.flush()
            await self._user_repo.refresh(user)

        wallet = await self._wallet_repo.get_by_user_id(user.id)
        is_new_wallet = wallet is None
        if wallet is None:
            wallet = await self._wallet_repo.create_wallet(user.id)

        return UserRegistrationResult(
            user=user,
            wallet=wallet,
            is_new_user=is_new_user,
            is_new_wallet=is_new_wallet,
        )

    async def get_user_profile(self, user_id: int) -> User | None:
        """Return the user by Telegram id, or ``None`` if unknown.

        Thin pass-through over :meth:`UserRepository.get_by_id`; kept on
        the service so that callers (future ``/start`` handler, profile
        card, ``/и`` command) talk to a single layer and we can later
        enrich the response (eager-load wallet, compute reputation
        stats) without touching every call site.

        Args:
            user_id: Telegram user id.

        Returns:
            The matching :class:`User`, or ``None``.
        """
        return await self._user_repo.get_by_id(user_id)
