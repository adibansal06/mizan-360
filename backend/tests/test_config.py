from collections.abc import Callable
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from mizan.config import AiSettings, EmbeddingSettings, Settings, find_repo_root

MakeSettings = Callable[..., Settings]


def test_missing_required_settings_fail_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("APP_ENV", "SECRET_KEY", "DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None)
    missing = {e["loc"][0] for e in error.value.errors() if e["type"] == "missing"}
    assert missing == {"app_env", "secret_key", "database_url"}


def test_values_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("SECRET_KEY", "k" * 40)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@h/db")
    settings = Settings(_env_file=None)
    assert settings.app_env == "local"
    assert settings.secret_key.get_secret_value() == "k" * 40


def test_unknown_environment_is_rejected(make_settings: MakeSettings) -> None:
    with pytest.raises(ValidationError):
        make_settings(app_env="production")


def test_short_secret_is_rejected_without_revealing_it(make_settings: MakeSettings) -> None:
    with pytest.raises(ValidationError) as error:
        make_settings(secret_key="hunter2")
    assert "hunter2" not in str(error.value)


def test_placeholder_secret_is_rejected_on_the_public_demo(make_settings: MakeSettings) -> None:
    placeholder = "change-me-generate-a-long-random-string"
    assert make_settings(app_env="local", secret_key=placeholder)
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        make_settings(app_env="demo", secret_key=placeholder)


def test_secrets_are_hidden_when_settings_are_printed(make_settings: MakeSettings) -> None:
    settings = make_settings(database_url="postgresql+psycopg://u:s3cr3tpw@h/db")
    assert "s3cr3tpw" not in repr(settings)
    assert "x" * 40 not in repr(settings)


@pytest.mark.parametrize(
    "installed_at", ["src/mizan/config.py", "lib/python3.12/site-packages/mizan/config.py"]
)
def test_no_repo_folder_is_assumed_outside_the_repo(tmp_path: Path, installed_at: str) -> None:
    assert find_repo_root(tmp_path / installed_at) is None
    assert find_repo_root(Path("/mizan/config.py")) is None  # too close to the root


def test_repo_folder_is_found_in_a_checkout(tmp_path: Path) -> None:
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "pyproject.toml").touch()
    assert find_repo_root(tmp_path / "backend" / "src" / "mizan" / "config.py") == tmp_path


# ---- AI ----


def make_ai_settings(**values: object) -> AiSettings:
    return AiSettings(_env_file=None, **values)  # type: ignore[arg-type]


def test_the_app_starts_without_any_ai_setting() -> None:
    settings = make_ai_settings()
    assert settings.anthropic_api_key is None
    assert settings.llm_daily_budget_usd == Decimal("2.00")
    assert settings.llm_per_document_budget_usd == Decimal("0.10")


def test_empty_and_placeholder_values_mean_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("ANTHROPIC_API_KEY", "LLM_DAILY_BUDGET_USD"):
        monkeypatch.setenv(name, "")
    for name in ("LLM_PROVIDER", "LLM_MODEL"):
        monkeypatch.setenv(name, "replace-after-spike")
    settings = make_ai_settings()
    assert settings.anthropic_api_key is None
    assert settings.llm_model == AiSettings.model_fields["llm_model"].default
    assert settings.llm_daily_budget_usd == Decimal("2.00")


def test_the_api_holds_only_the_key_for_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "sk-secret")
    assert "anthropic_api_key" not in EmbeddingSettings.model_fields
    assert "sk-secret" not in repr(EmbeddingSettings(_env_file=None))


def test_no_ai_key_is_in_the_general_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("anthropic_api_key", "gemini_api_key"):
        monkeypatch.setenv(name.upper(), "sk-secret")
        assert name not in Settings.model_fields
        settings = make_ai_settings()
        assert "sk-secret" not in repr(settings)
        assert getattr(settings, name) is not None


@pytest.mark.parametrize(
    "fault",
    [
        "llm:timeout",
        "llm:bad_output",
        "google:timeout",
        "google:429",
        "google:500",
        "embedding:timeout",
        "embedding:429",
        "embedding:500",
    ],
)
def test_planned_faults(
    fault: str, make_settings: MakeSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MIZAN_FAULT", "")
    assert make_settings().mizan_fault is None
    assert make_settings(mizan_fault=fault).mizan_fault == fault
    with pytest.raises(ValidationError, match="MIZAN_FAULT"):
        make_settings(mizan_fault=fault, app_env="demo")


@pytest.mark.parametrize(
    "wrong",
    [{"llm_model": "unknown-model"}, {"llm_provider": "openai"},
     {"llm_daily_budget_usd": "-1"}],
)  # fmt: skip
def test_wrong_ai_settings_are_refused(wrong: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make_ai_settings(**wrong)


@pytest.mark.parametrize(
    ("provider", "model"),
    [("gemini", "claude-haiku-5-5"), ("anthropic", "gemini-3.5-flash-lite")],
)
def test_a_model_of_the_other_provider_is_refused(provider: str, model: str) -> None:
    with pytest.raises(ValidationError, match="LLM_MODEL") as error:
        make_ai_settings(llm_provider=provider, llm_model=model, gemini_api_key="sk-secret")
    assert "sk-secret" not in str(error.value)


def test_a_model_of_the_chosen_provider_is_accepted() -> None:
    settings = make_ai_settings(llm_provider="gemini", llm_model="gemini-3.5-flash-lite")
    assert settings.llm_model == "gemini-3.5-flash-lite"


def test_an_unknown_fault_is_refused(make_settings: MakeSettings) -> None:
    with pytest.raises(ValidationError):
        make_settings(mizan_fault="llm:typo")
