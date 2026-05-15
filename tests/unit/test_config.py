"""Unit tests for src/bot/config.py."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from src.bot.config import Settings


def make_settings(**kwargs: object) -> Settings:
    """Instantiate Settings with minimal required fields and test overrides.

    Passes _env_file=None to prevent loading any .env file from disk,
    ensuring tests are fully isolated from the local environment.
    """
    defaults: dict[str, object] = {
        "tg_bot_token": "123456:AAABBBCCC-test",
        "postgres_password": "testpass",
        "redis_password": "redispass",
    }
    defaults.update(kwargs)
    return Settings(_env_file=None, **defaults)  # type: ignore[call-arg]


class TestIntListParsing:
    def test_admin_ids_comma_string(self) -> None:
        s = make_settings(admin_ids="1,2,3")
        assert s.admin_ids == [1, 2, 3]

    def test_admin_ids_single_value(self) -> None:
        s = make_settings(admin_ids="8400371392")
        assert s.admin_ids == [8_400_371_392]

    def test_admin_ids_with_spaces(self) -> None:
        s = make_settings(admin_ids="1, 2, 3")
        assert s.admin_ids == [1, 2, 3]

    def test_reputation_chat_ids_empty_string(self) -> None:
        s = make_settings(reputation_chat_ids="")
        assert s.reputation_chat_ids == []

    def test_reputation_chat_ids_negative_ids(self) -> None:
        s = make_settings(reputation_chat_ids="-100123,-100456")
        assert s.reputation_chat_ids == [-100123, -100456]

    def test_admin_ids_empty_list_default(self) -> None:
        s = make_settings()
        assert s.admin_ids == []

    def test_reputation_chat_ids_whitespace_only(self) -> None:
        s = make_settings(reputation_chat_ids="   ")
        assert s.reputation_chat_ids == []


class TestDatabaseUrl:
    def test_database_url_basic(self) -> None:
        s = make_settings(
            postgres_user="garant",
            postgres_password="mypassword",
            postgres_host="localhost",
            postgres_port=5432,
            postgres_db="garant",
        )
        assert s.database_url == "postgresql+asyncpg://garant:mypassword@localhost:5432/garant"

    def test_database_url_special_chars_in_password(self) -> None:
        s = make_settings(
            postgres_user="garant",
            postgres_password="p@ss#word!",
            postgres_host="db",
            postgres_port=5432,
            postgres_db="garant",
        )
        # quote_plus encodes @, #, ! etc.
        assert "p%40ss%23word%21" in s.database_url
        assert s.database_url.startswith("postgresql+asyncpg://garant:")

    def test_database_url_scheme(self) -> None:
        s = make_settings()
        assert s.database_url.startswith("postgresql+asyncpg://")


class TestRedisUrl:
    def test_redis_url_basic(self) -> None:
        s = make_settings(
            redis_password="redispass",
            redis_host="localhost",
            redis_port=6379,
            redis_db=0,
        )
        assert s.redis_url == "redis://:redispass@localhost:6379/0"

    def test_redis_url_non_default_db(self) -> None:
        s = make_settings(redis_password="pass", redis_db=2)
        assert s.redis_url.endswith("/2")

    def test_redis_url_special_chars_in_password(self) -> None:
        s = make_settings(redis_password="r3d!s@pass")
        assert "r3d%21s%40pass" in s.redis_url


class TestDecimalFields:
    def test_commission_pct_is_decimal(self) -> None:
        s = make_settings(commission_pct="3.00")
        assert isinstance(s.commission_pct, Decimal)
        assert s.commission_pct == Decimal("3.00")

    def test_min_deal_amount_is_decimal(self) -> None:
        s = make_settings(min_deal_amount_usdt="1.5")
        assert isinstance(s.min_deal_amount_usdt, Decimal)

    def test_commission_default_is_decimal(self) -> None:
        s = make_settings()
        assert isinstance(s.commission_pct, Decimal)


class TestLogFormat:
    def test_log_format_text_accepted(self) -> None:
        s = make_settings(log_format="text")
        assert s.log_format == "text"

    def test_log_format_json_accepted(self) -> None:
        s = make_settings(log_format="json")
        assert s.log_format == "json"

    def test_log_format_invalid_raises(self) -> None:
        with pytest.raises(ValidationError):
            make_settings(log_format="xml")

    def test_log_format_invalid_yaml_raises(self) -> None:
        with pytest.raises(ValidationError):
            make_settings(log_format="yaml")

    def test_log_level_normalized_to_upper(self) -> None:
        s = make_settings(log_level="debug")
        assert s.log_level == "DEBUG"


class TestWebhookValidation:
    def test_webhook_url_required_when_enabled(self) -> None:
        with pytest.raises(ValidationError):
            make_settings(tg_use_webhook=True, tg_webhook_url="")

    def test_webhook_disabled_without_url_ok(self) -> None:
        s = make_settings(tg_use_webhook=False, tg_webhook_url="")
        assert s.tg_use_webhook is False

    def test_webhook_enabled_with_url_ok(self) -> None:
        s = make_settings(
            tg_use_webhook=True,
            tg_webhook_url="https://bot.example.com/webhook/telegram",
        )
        assert s.tg_use_webhook is True
