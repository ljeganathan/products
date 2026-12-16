import base64
import binascii
from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Environment-driven configuration. No defaults for secrets."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    app_env: str = "development"  # development | production
    database_url: str = Field(..., description="postgresql+psycopg://user:pass@host:5432/db")
    cors_origins: str = "http://localhost:5173"
    log_level: str = "INFO"

    # PII protection: 32 random bytes each, base64-encoded
    pii_enc_key: str = Field(..., description="AES-256-GCM key (base64)")
    pii_hmac_key: str = Field(..., description="HMAC-SHA256 blind-index key (base64)")

    # Login. Turn off only for a throwaway local test; the API then treats every caller as the owner.
    auth_enabled: bool = True
    session_idle_hours: int = 12
    session_max_days: int = 7
    # Sent only over HTTPS when true. Default: on in production. Set false only to reach a production stack over plain http
    # on a LAN address (browsers accept Secure cookies on http://localhost, but not on other http addresses).
    cookie_secure: bool | None = None

    # AI assistant (Phase 11). The key lives only here, never in the database or a log. Off until the owner opts in.
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_base_url: str = (
        "https://api.openai.com/v1"  # change only for a proxy; production requires https
    )
    ai_daily_call_limit: int = 30

    max_upload_bytes: int = 10 * 1024 * 1024
    amfi_navall_url: str = "https://www.amfiindia.com/spages/NAVAll.txt"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def secure_cookies(self) -> bool:
        return self.is_production if self.cookie_secure is None else self.cookie_secure

    @model_validator(mode="after")
    def _production_must_be_safe(self):
        """A production start refuses to run with a setup that would quietly weaken the protections."""
        if not self.is_production:
            return self
        bad: list[str] = []
        for name in ("pii_enc_key", "pii_hmac_key"):
            try:
                ok = len(base64.b64decode(getattr(self, name), validate=True)) == 32
            except (binascii.Error, ValueError):
                ok = False
            if not ok:
                bad.append(f"{name.upper()} must be 32 random bytes, base64-encoded")
        if self.pii_enc_key == self.pii_hmac_key:
            bad.append("PII_ENC_KEY and PII_HMAC_KEY must be different keys")
        pw = urlsplit(self.database_url).password or ""
        if len(pw) < 12 or pw.lower() in {
            "change-me",
            "changeme",
            "password",
            "postgres",
            "wealthpilot",
        }:
            bad.append("the database password is too weak (use at least 12 random characters)")
        if not self.auth_enabled:
            bad.append("AUTH_ENABLED must stay true")
        origins = self.cors_origin_list
        if self.openai_api_key and not self.openai_base_url.lower().startswith("https://"):
            bad.append("OPENAI_BASE_URL must use https when an API key is set")
        if "*" in origins:
            bad.append("CORS_ORIGINS must not contain *")
        if bad:
            raise ValueError("Unsafe production configuration: " + "; ".join(bad))
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
