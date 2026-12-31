"""The frontend's types are generated from the OpenAPI file, so it must tell the truth."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient

from mizan.config import REPO_ROOT, Settings
from mizan.errors import ErrorResponse
from mizan.main import create_app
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
        ("/api/v1/auth/password", "post", {"401", "403", "422", "429"}),
        ("/api/v1/auth/me", "get", {"401", "403"}),
        ("/api/v1/users", "get", {"401", "403"}),
        ("/api/v1/documents", "post", {"401", "403", "413", "415", "422"}),
        ("/api/v1/documents", "get", {"401", "403", "422"}),
        ("/api/v1/documents/counts", "get", {"401", "403", "422"}),
        ("/api/v1/documents/vendors", "get", {"401", "403"}),
        ("/api/v1/ops/summary", "get", {"401", "403"}),
        ("/api/v1/limits", "get", {"401", "403"}),
        ("/api/v1/limits", "post", {"401", "403", "409", "422"}),
        ("/api/v1/home", "get", {"401", "403"}),
        ("/api/v1/documents/{document_id}", "get", {"401", "403", "404", "422"}),
        ("/api/v1/documents/{document_id}/file", "get", {"401", "403", "404", "422"}),
        (
            "/api/v1/documents/{document_id}/pages/{page_no}/image",
            "get",
            {"401", "403", "404", "422"},
        ),
        (
            "/api/v1/documents/{document_id}/pages/{page_no}/blank",
            "post",
            {"401", "403", "404", "409", "422"},
        ),
        ("/api/v1/documents/{document_id}/retry", "post", {"401", "403", "404", "409", "422"}),
        ("/api/v1/documents/{document_id}/result", "get", {"401", "403", "404", "422"}),
        ("/api/v1/documents/{document_id}/history", "get", {"401", "403", "404", "422"}),
        ("/api/v1/documents/{document_id}/investigation", "get", {"401", "403", "404", "422"}),
        (
            "/api/v1/documents/{document_id}/investigation",
            "post",
            {"401", "403", "404", "409", "422"},
        ),
        ("/api/v1/documents/{document_id}/decisions", "post", {"401", "403", "404", "409", "422"}),
        ("/api/v1/documents/{document_id}/type", "post", {"401", "403", "404", "409", "422"}),
        (
            "/api/v1/documents/{document_id}/fields",
            "patch",
            {"401", "403", "404", "409", "422"},
        ),
        ("/api/v1/vendors", "get", {"401", "403", "422"}),
        ("/api/v1/vendors/{vendor_id}/contacts", "get", {"401", "403", "404", "422"}),
        ("/api/v1/vendors/{vendor_id}/contacts", "post", {"401", "403", "404", "409", "422"}),
        (
            "/api/v1/vendors/{vendor_id}/contacts/{contact_id}",
            "delete",
            {"401", "403", "404", "422"},
        ),
        ("/api/v1/documents/{document_id}/emails", "get", {"401", "403", "404", "422"}),
        ("/api/v1/documents/{document_id}/emails", "post", {"401", "403", "404", "409", "422"}),
        (
            "/api/v1/documents/{document_id}/emails/{email_id}",
            "patch",
            {"401", "403", "404", "409", "422"},
        ),
        *(
            (
                f"/api/v1/documents/{{document_id}}/emails/{{email_id}}/{step}",
                "post",
                {"401", "403", "404", "409", "422"},
            )
            for step in ("confirm", "send", "settle")
        ),
        ("/api/v1/questions", "post", {"401", "403", "404", "409", "422"}),
        (
            "/api/v1/questions/conversations/{conversation_id}",
            "get",
            {"401", "403", "404", "422"},
        ),
        ("/api/v1/questions/{question_id}/retry", "post", {"401", "403", "404", "409", "422"}),
        ("/api/v1/policies", "get", {"401", "403"}),
        ("/api/v1/policies/{policy_id}", "get", {"401", "403", "404", "422"}),
        ("/api/v1/policies/search", "post", {"401", "403", "404", "422"}),
        ("/api/v1/integrations/google", "get", {"401", "403"}),
        ("/api/v1/integrations/google/connect", "post", {"401", "403", "409"}),
        ("/api/v1/integrations/google/callback", "get", {"401", "403", "422"}),
        ("/api/v1/integrations/google/disconnect", "post", {"401", "403", "409"}),
        ("/api/v1/integrations/google/picker-token", "post", {"401", "403", "409"}),
        ("/api/v1/integrations/tracker", "get", {"401", "403"}),
        ("/api/v1/integrations/tracker/check", "post", {"401", "403", "409", "422"}),
        ("/api/v1/integrations/tracker/prepare", "post", {"401", "403", "409", "422"}),
        ("/api/v1/integrations/tracker/link", "post", {"401", "403", "409"}),
        ("/api/v1/integrations/tracker/send-missing", "post", {"401", "403", "409"}),
        (
            "/api/v1/documents/{document_id}/sync/retry",
            "post",
            {"401", "403", "404", "409", "422"},
        ),
        (
            "/api/v1/documents/{document_id}/sync/resolve",
            "post",
            {"401", "403", "404", "409", "422"},
        ),
        ("/api/v1/documents/{document_id}/vendor", "get", {"401", "403", "404", "422"}),
        (
            "/api/v1/documents/{document_id}/vendor/link",
            "post",
            {"401", "403", "404", "409", "422"},
        ),
        (
            "/api/v1/documents/{document_id}/vendor/confirm",
            "post",
            {"401", "403", "404", "409", "422"},
        ),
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


# ---- No route is hidden from the OpenAPI file, except these ----


@pytest.fixture
def full_app(tmp_path: Path, make_settings: Callable[..., Settings]) -> FastAPI:
    """With a frontend folder, as in the real image."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>Mizan</title>")
    return create_app(make_settings(frontend_dir=tmp_path))


def hidden_routes(app: FastAPI) -> set[str]:
    """Paths with at least one method that the OpenAPI file doesn't describe."""
    documented = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    return {
        str(route.path_format or route.path)
        # Not app.routes: that hides the routes inside each included router.
        for route in iter_route_contexts(app.routes)
        for method in (route.methods or {"ANY"}) - {"HEAD"}  # Starlette adds HEAD to every GET
        if (method, route.path_format) not in documented
    }


def test_only_the_listed_routes_are_hidden(full_app: FastAPI) -> None:
    assert hidden_routes(full_app) == {
        "/api",
        "/api/{path}",
        "/api/v1/openapi.json",
        "/docs",
    }


def test_a_hidden_route_inside_a_router_is_noticed(full_app: FastAPI) -> None:
    before = hidden_routes(full_app)
    inner, outer = APIRouter(prefix="/inner"), APIRouter(prefix="/api/v1")

    @inner.get("/secret", include_in_schema=False)
    def secret() -> None:
        return None

    outer.include_router(inner)
    full_app.include_router(outer)
    assert hidden_routes(full_app) - before == {"/api/v1/inner/secret"}


def test_the_docs_page_works(full_app: FastAPI) -> None:
    assert "/api/v1/openapi.json" in TestClient(full_app).get("/docs").text
