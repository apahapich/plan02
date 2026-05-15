"""Application settings loaded from environment variables / .env file."""

from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import quote_plus

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ── Telegram ──────────────────────────────────────────────────────────────
    tg_bot_token: SecretStr
    tg_bot_username: str = ""
    tg_webhook_url: str = ""
    tg_webhook_secret: SecretStr = SecretStr("")
    tg_webhook_host: str = "0.0.0.0"
    tg_webhook_port: int = 8080
    tg_use_webhook: bool = False

    # ── Admins / reputation ───────────────────────────────────────────────────
    admin_ids: list[int] = Field(default_factory=list)
    reputation_chat_ids: list[int] = Field(default_factory=list)

    # ── PostgreSQL ────────────────────────────────────────────────────────────
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "garant"
    postgres_password: SecretStr
    postgres_db: str = "garant"

    # ── Redis ─────────────────────────────────────────────────────────────────
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_password: SecretStr
    redis_db: int = 0

    # ── CryptoBot ─────────────────────────────────────────────────────────────
    cryptobot_api_token: SecretStr = SecretStr("")
    cryptobot_base_url: str = "https://pay.crypt.bot/api"
    cryptobot_webhook_secret: SecretStr = SecretStr("")
    cryptobot_testnet: bool = True

    # ── Sentry ────────────────────────────────────────────────────────────────
    sentry_dsn: str = ""
    sentry_environment: str = "dev"
    sentry_traces_sample_rate: float = 0.1

    # ── Limits ────────────────────────────────────────────────────────────────
    deal_timeout_minutes: int = 15
    commission_pct: Decimal = Decimal("3.00")
    min_deal_amount_usdt: Decimal = Decimal("1")
    max_deal_amount_usdt: Decimal = Decimal("100000")
    max_daily_withdraw_usdt: Decimal = Decimal("5000")

    # ── Logging ───────────────────────────────────────────────────────────────
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"

    # ── Validators ────────────────────────────────────────────────────────────

    @field_validator("admin_ids", "reputation_chat_ids", mode="before")
    @classmethod
    def parse_int_list(cls, v: object) -> list[int] | object:
        """Parse comma-separated string into list of ints; empty string → []."""
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                return []
            return [int(item.strip()) for item in stripped.split(",") if item.strip()]
        return v

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, v: object) -> object:
        """Normalize log level to upper-case."""
        if isinstance(v, str):
            return v.upper()
        return v

    @model_validator(mode="after")
    def check_webhook_config(self) -> "Settings":
        """Require tg_webhook_url when webhook mode is enabled."""
        if self.tg_use_webhook and not self.tg_webhook_url:
            raise ValueError("TG_WEBHOOK_URL must be set when TG_USE_WEBHOOK=true")
        return self

    # ── Computed URLs ─────────────────────────────────────────────────────────

    @property
    def database_url(self) -> str:
        """Async-compatible PostgreSQL DSN for SQLAlchemy."""
        user = quote_plus(self.postgres_user)
        password = quote_plus(self.postgres_password.get_secret_value())
        return (
            f"postgresql+asyncpg://{user}:{password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def redis_url(self) -> str:
        """Redis DSN with password auth."""
        password = quote_plus(self.redis_password.get_secret_value())
        return f"redis://:{password}@{self.redis_host}:{self.redis_port}/{self.redis_db}"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings singleton. Use as a dependency."""
    return Settings()
