"""A production start refuses unsafe settings; development stays easy."""

import base64
import os

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def make(**over) -> Settings:
    base = dict(
        app_env="production",
        database_url="postgresql+psycopg://wp:Zx9-kLm2-Qw7r-Tn4v@db:5432/wp",
        pii_enc_key=key(),
        pii_hmac_key=key(),
    )
    return Settings(**{**base, **over})


def test_a_sound_production_setup_starts():
    s = make()
    assert s.is_production and s.secure_cookies is True


@pytest.mark.parametrize(
    "over, words",
    [
        ({"pii_enc_key": "not base64!!"}, "PII_ENC_KEY"),
        ({"pii_hmac_key": base64.b64encode(b"short").decode()}, "PII_HMAC_KEY"),
        ({"pii_hmac_key": "SAME"}, "different"),
        ({"database_url": "postgresql+psycopg://wp:change-me@db:5432/wp"}, "password"),
        ({"database_url": "postgresql+psycopg://wp:short@db:5432/wp"}, "password"),
        ({"database_url": "postgresql+psycopg://wp@db:5432/wp"}, "password"),
        ({"auth_enabled": False}, "AUTH_ENABLED"),
        ({"cors_origins": "http://a.example,*"}, "CORS"),
        (
            {"openai_api_key": "sk-x", "openai_base_url": "http://proxy.example/v1"},
            "OPENAI_BASE_URL",
        ),
    ],
)
def test_unsafe_production_settings_are_refused(over, words):
    k = key()
    if over.get("pii_hmac_key") == "SAME":
        over = {"pii_enc_key": k, "pii_hmac_key": k}
    with pytest.raises(ValidationError) as e:
        make(**over)
    assert words in str(e.value)


def test_every_problem_is_listed_at_once():
    with pytest.raises(ValidationError) as e:
        make(auth_enabled=False, cors_origins="*", pii_enc_key="x")
    msg = str(e.value)
    assert "AUTH_ENABLED" in msg and "CORS" in msg and "PII_ENC_KEY" in msg


def test_development_is_not_restricted():
    s = Settings(
        app_env="development",
        database_url="postgresql+psycopg://u:p@db/x",
        pii_enc_key="anything",
        pii_hmac_key="anything",
        auth_enabled=False,
    )
    assert not s.is_production and s.secure_cookies is False


def test_cookie_secure_can_be_overridden_for_a_lan_address():
    assert make(cookie_secure=False).secure_cookies is False
    assert (
        Settings(
            app_env="development",
            database_url="x",
            pii_enc_key="a",
            pii_hmac_key="b",
            cookie_secure=True,
        ).secure_cookies
        is True
    )


def test_migration_head_is_found_when_the_package_is_installed_elsewhere(tmp_path, monkeypatch):
    """The production image installs the package into site-packages and keeps alembic.ini in /app."""
    from app.services import health

    here = health.expected_migration_head()
    assert here
    monkeypatch.setattr(
        health, "__file__", str(tmp_path / "site-packages" / "app" / "services" / "health.py")
    )
    monkeypatch.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    assert health.expected_migration_head() == here
    monkeypatch.chdir(tmp_path)
    assert (
        health.expected_migration_head() is None
    )  # nowhere to look: reported as not ready, never a crash
