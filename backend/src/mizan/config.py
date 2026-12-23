"""Application settings, read from environment variables (or the repo's .env in development).

The app refuses to start if a required value is missing or unsafe.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
PLACEHOLDER = "change-me"

_CONFIG = SettingsConfigDict(
    env_file=REPO_ROOT / ".env",
    extra="ignore",
    hide_input_in_errors=True,  # a rejected secret must not appear in the error message
)


class Settings(BaseSettings):
    """What the running app needs."""

    model_config = _CONFIG

    app_env: Literal["local", "ci", "demo"]
    secret_key: SecretStr = Field(min_length=32)
    database_url: SecretStr
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @model_validator(mode="after")
    def _no_placeholder_secret_in_public(self) -> "Settings":
        if self.app_env == "demo" and PLACEHOLDER in self.secret_key.get_secret_value():
            raise ValueError("SECRET_KEY still has its placeholder value")
        return self


class MigrationSettings(BaseSettings):
    """What the migration command needs. Kept apart so the app never holds owner rights."""

    model_config = _CONFIG

    migration_database_url: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()
