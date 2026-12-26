"""Application settings, read from environment variables (or the repo's .env in development).

The app refuses to start if a required value is missing or unsafe.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mizan.prices import PRICES


def find_repo_root(this_file: Path) -> Path | None:
    """The checkout this file belongs to, or None when installed as a package (in the image)."""
    parents = this_file.parents
    if len(parents) > 3 and (parents[3] / "backend" / "pyproject.toml").is_file():
        return parents[3]
    return None


REPO_ROOT = find_repo_root(Path(__file__).resolve())
PLACEHOLDER = "change-me"
NOT_CHOSEN = "replace-after-spike"  # as in .env.example

_CONFIG = SettingsConfigDict(
    env_file=REPO_ROOT / ".env" if REPO_ROOT else None,
    env_ignore_empty=True,  # compose passes a variable that isn't set as an empty text
    extra="ignore",
    hide_input_in_errors=True,  # a rejected secret must not appear in the error message
)


class Settings(BaseSettings):
    """What the running app needs."""

    model_config = _CONFIG

    app_env: Literal["local", "ci", "demo"]
    secret_key: SecretStr = Field(min_length=32)
    database_url: SecretStr
    demo_password: SecretStr | None = Field(default=None, min_length=12)  # for mizan.seed only
    frontend_dir: Path | None = None  # the built frontend; unset in development (Vite serves it)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Makes an outside call fail on purpose (mizan.external), to show what Mizan does then.
    mizan_fault: Literal["llm:timeout", "llm:429", "llm:500", "llm:bad_output"] | None = None

    @model_validator(mode="after")
    def _nothing_unsafe_in_public(self) -> "Settings":
        if self.app_env == "demo":
            if self.mizan_fault:
                raise ValueError("MIZAN_FAULT can't be used on the public site")
            for name in ("secret_key", "demo_password"):
                secret: SecretStr | None = getattr(self, name)
                if secret and PLACEHOLDER in secret.get_secret_value():
                    raise ValueError(f"{name.upper()} still has its placeholder value")
        return self


class AiSettings(BaseSettings):
    """For the worker and the evals. The api never loads this, so it never holds the key."""

    model_config = _CONFIG

    llm_provider: Literal["anthropic"] = "anthropic"
    llm_model: str | None = None  # until the two models are compared (ADR-006a)
    anthropic_api_key: SecretStr | None = None
    llm_daily_budget_usd: Decimal = Field(default=Decimal("2.00"), ge=0)  # per client
    llm_per_document_budget_usd: Decimal = Field(default=Decimal("0.10"), ge=0)

    @model_validator(mode="before")
    @classmethod
    def _placeholders_mean_unset(cls, values: dict[str, object]) -> dict[str, object]:
        return {name: value for name, value in values.items() if value != NOT_CHOSEN}

    @field_validator("llm_model")
    @classmethod
    def _model_has_a_price(cls, model: str | None) -> str | None:
        if model is not None and model not in PRICES:
            raise ValueError("LLM_MODEL must be one of: " + ", ".join(sorted(PRICES)))
        return model


class MigrationSettings(BaseSettings):
    """What the migration command needs. Kept apart so the app never holds owner rights."""

    model_config = _CONFIG

    migration_database_url: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()
