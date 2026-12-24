"""The frontend's types are generated from the OpenAPI file, so it must tell the truth."""

import json
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from mizan.config import REPO_ROOT
from mizan.errors import ErrorResponse
from mizan.openapi import openapi_json


@pytest.fixture(scope="module")
def spec() -> dict[str, Any]:
    result: dict[str, Any] = json.loads(openapi_json())
    return result


def test_committed_file_matches_the_app() -> None:
    assert REPO_ROOT is not None
    committed = (REPO_ROOT / "frontend" / "openapi.json").read_text(encoding="utf-8")
    assert committed == openapi_json(), "Run: uv run python -m mizan.openapi"


def test_every_declared_error_uses_our_format(spec: dict[str, Any]) -> None:
    ours = {"application/json": {"schema": {"$ref": "#/components/schemas/ErrorResponse"}}}
    for path, operations in spec["paths"].items():
        for method, operation in operations.items():
            for status, response in operation["responses"].items():
                if status.startswith("4"):
                    assert response["content"] == ours, f"{method} {path} {status}"
    assert "HTTPValidationError" not in spec["components"]["schemas"]


@pytest.mark.parametrize(
    ("path", "method", "errors"),
    [
        ("/api/v1/auth/login", "post", {"401", "403", "422", "429"}),
        ("/api/v1/auth/logout", "post", {"401", "403"}),
        ("/api/v1/auth/me", "get", {"401"}),
        ("/api/v1/users", "get", {"401", "403"}),
    ],
)
def test_routes_declare_their_errors(
    spec: dict[str, Any], path: str, method: str, errors: set[str]
) -> None:
    declared = spec["paths"][path][method]["responses"]
    assert {status for status in declared if status.startswith("4")} == errors


def test_real_errors_match_the_declared_format(app: FastAPI) -> None:
    client = TestClient(app)
    not_logged_in = client.get("/api/v1/auth/me")
    invalid = client.post("/api/v1/auth/login", json={"username": "a b"})
    assert (not_logged_in.status_code, invalid.status_code) == (401, 422)
    for response in (not_logged_in, invalid):
        parsed = ErrorResponse.model_validate(response.json(), extra="forbid")
        assert parsed.model_dump() == response.json()
