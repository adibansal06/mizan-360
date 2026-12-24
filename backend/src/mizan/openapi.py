"""Writes the API description that the frontend's types are generated from.

Run with: uv run python -m mizan.openapi (a test fails if the committed file is out of date)
"""

import json

from mizan.config import REPO_ROOT, Settings
from mizan.main import create_app


def openapi_json() -> str:
    # Nothing connects: these values only satisfy the settings check.
    settings = Settings(
        _env_file=None,
        app_env="ci",
        secret_key="x" * 32,
        database_url="postgresql+psycopg://unused",
        frontend_dir=None,
    )
    return json.dumps(create_app(settings).openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    if REPO_ROOT is None:
        raise SystemExit("Run this from a checkout of the repo")
    path = REPO_ROOT / "frontend" / "openapi.json"
    path.write_text(openapi_json(), encoding="utf-8", newline="\n")
