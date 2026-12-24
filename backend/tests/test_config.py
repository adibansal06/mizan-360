from collections.abc import Callable
from pathlib import Path

import pytest
from pydantic import ValidationError

from mizan.config import Settings, find_repo_root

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
