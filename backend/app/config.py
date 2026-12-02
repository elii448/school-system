"""Application settings and the process-wide clock.

Values come from the environment or ``backend/.env``. One ``settings`` object is
imported everywhere so a test can mutate it in place (or clear the cache after
changing the environment) without monkeypatching module globals.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "production"]


def utcnow() -> dt.datetime:
    """Timezone-aware UTC now. Every persisted timestamp goes through this."""
    return dt.datetime.now(tz=dt.UTC)


class Settings(BaseSettings):
    """Runtime configuration. Field names map to upper-case environment keys."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "School Management System"
    app_version: str = "0.1.0"
    environment: Environment = "development"

    database_url: str = "sqlite+aiosqlite:///./data/school.db"

    session_cookie_name: str = "sms_session"
    session_ttl_hours: int = Field(default=12, ge=1, le=24 * 30)
    # A secure cookie is mandatory in production; see the validator below.
    session_secure: bool = False
    secret_key: str = "development-only-not-a-real-secret"

    currency: str = "PHP"
    locale: str = "en-PH"
    timezone: str = "Asia/Manila"

    backup_dir: str = "./data/backups"

    login_max_failures: int = Field(default=5, ge=1)
    login_lockout_minutes: int = Field(default=15, ge=1)

    allowed_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://localhost:8080"]
    )

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _parse_origins(cls, value: object) -> object:
        """Accept both a JSON list and a comma-separated string."""
        if isinstance(value, str) and not value.lstrip().startswith("["):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @model_validator(mode="after")
    def _enforce_production_cookie(self) -> Settings:
        if self.environment == "production" and not self.session_secure:
            self.session_secure = True
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def now(self) -> dt.datetime:
        """Timezone-aware current instant (UTC)."""
        return utcnow()

    def today(self) -> dt.date:
        """Today's date in the configured display timezone."""
        return self.now().astimezone(self.tz).date()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings: Settings = get_settings()
