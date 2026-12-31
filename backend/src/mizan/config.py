"""Application settings, read from environment variables (or the repo's .env in development).

The app refuses to start if a required value is missing or unsafe.
"""

from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from mizan.prices import PRICES, Provider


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
    # False on the public demo: its accounts are shared, so one visitor could lock everybody out.
    allow_password_change: bool = True
    # Google's Testing mode, where a permission ends after 7 days. Google doesn't tell us which.
    google_test_mode: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # Makes an outside call fail on purpose (mizan.external), to show what Mizan does then.
    mizan_fault: (
        Literal[
            "llm:timeout", "llm:429", "llm:500", "llm:bad_output",
            "google:timeout", "google:429", "google:500",
            "embedding:timeout", "embedding:429", "embedding:500",
        ] | None
    ) = None  # fmt: skip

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


class EmbeddingSettings(BaseSettings):
    """For the policy search. The worker sends the sections, and the api sends the question while
    the user waits, so the api holds this one key too. The budget is the one of the reading AI."""

    model_config = _CONFIG

    gemini_api_key: SecretStr | None = None
    llm_daily_budget_usd: Decimal = Field(default=Decimal("2.00"), ge=0)
    llm_per_document_budget_usd: Decimal = Field(default=Decimal("0.10"), ge=0)


class AiSettings(BaseSettings):
    """For the worker and the evals. The api never loads this, so it never reads documents."""

    model_config = _CONFIG

    llm_provider: Provider = "anthropic"
    llm_model: str | None = None  # must belong to llm_provider
    anthropic_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    llm_daily_budget_usd: Decimal = Field(default=Decimal("2.00"), ge=0)  # per client
    llm_per_document_budget_usd: Decimal = Field(default=Decimal("0.10"), ge=0)
    # Calls to the AI for Ask Mizan, per client and Indian day. An assumption: Google gives 500 a
    # day for everything, and questions must never stop the reading of documents.
    ask_daily_calls: int = Field(default=150, ge=0)

    @model_validator(mode="before")
    @classmethod
    def _placeholders_mean_unset(cls, values: dict[str, object]) -> dict[str, object]:
        return {name: value for name, value in values.items() if value != NOT_CHOSEN}

    @model_validator(mode="after")
    def _model_belongs_to_the_provider(self) -> "AiSettings":
        ours = [name for name, price in PRICES.items() if price.provider == self.llm_provider]
        if self.llm_model is not None and self.llm_model not in ours:
            raise ValueError(
                f"With LLM_PROVIDER={self.llm_provider}, LLM_MODEL must be one of: "
                + ", ".join(sorted(ours))
            )
        return self

    @property
    def api_key(self) -> SecretStr | None:
        """The chosen provider's own key. Never the other one."""
        return self.gemini_api_key if self.llm_provider == "gemini" else self.anthropic_api_key


class EmailSettings(BaseSettings):
    """The addresses that an email may go to, whatever is saved for a vendor. For the api and the
    worker. Empty: nothing can be sent."""

    model_config = _CONFIG

    email_allowed_recipients: str = ""  # separated by commas

    @property
    def allowed(self) -> frozenset[str]:
        """Exact addresses. There are no patterns, so "*@example.com" allows nobody."""
        each = (address.strip().lower() for address in self.email_allowed_recipients.split(","))
        return frozenset(address for address in each if address)


GOOGLE_CALLBACK_PATH = "/api/v1/integrations/google/callback"


class GoogleSettings(BaseSettings):
    """For the Google connection. Without them everything else works, so a wrong one never stops
    the app: it counts as missing, and the Integrations page names it."""

    model_config = _CONFIG

    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    google_oauth_redirect_uri: str | None = None
    google_picker_api_key: SecretStr | None = None
    google_project_number: str | None = None
    token_encryption_key: SecretStr | None = None

    @property
    def missing(self) -> list[str]:
        """The names of those that are missing or can't be right."""
        wrong = {
            "google_oauth_redirect_uri": not _is_callback(self.google_oauth_redirect_uri),
            "google_project_number": not (self.google_project_number or "").isdecimal(),
            "token_encryption_key": not _is_fernet_key(self.token_encryption_key),
        }
        return [
            name.upper()
            for name in type(self).model_fields
            if getattr(self, name) is None or wrong.get(name)
        ]


def _is_callback(uri: str | None) -> bool:
    """HTTPS, or this computer. Google asks for the same."""
    url = urlsplit(uri or "")
    is_safe = url.scheme == "https" or (
        url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
    )
    return is_safe and url.path == GOOGLE_CALLBACK_PATH and not url.query


def _is_fernet_key(key: SecretStr | None) -> bool:
    try:
        Fernet(key.get_secret_value() if key else "")
    except ValueError:
        return False
    return True


class MigrationSettings(BaseSettings):
    """What the migration command needs. Kept apart so the app never holds owner rights."""

    model_config = _CONFIG

    migration_database_url: SecretStr


@lru_cache
def get_settings() -> Settings:
    return Settings()
