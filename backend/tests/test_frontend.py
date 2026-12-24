"""The API also serves the built frontend, without hiding its own errors behind index.html."""

from collections.abc import Callable
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mizan.config import Settings
from mizan.main import create_app

BROWSER = {"Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture
def site(tmp_path: Path, make_settings: Callable[..., Settings]) -> TestClient:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<title>Mizan</title>")
    (tmp_path / "assets" / "app-1a2b.js").write_text("start()")
    return TestClient(create_app(make_settings(frontend_dir=tmp_path)))


@pytest.mark.parametrize("path", ["/", "/login", "/cases/42"])
def test_pages_load_the_frontend(site: TestClient, path: str) -> None:
    response = site.get(path, headers=BROWSER)
    assert response.status_code == 200
    assert "<title>Mizan</title>" in response.text


def test_assets_are_served(site: TestClient) -> None:
    assert site.get("/assets/app-1a2b.js").text == "start()"


@pytest.mark.parametrize(
    "path", ["/api", "/api/", "/api/v1/nope", "/api/v1/users/", "/assets/old-9z.js", "/assets/"]
)
def test_missing_api_paths_and_assets_are_json_404s_even_for_a_browser(
    site: TestClient, path: str
) -> None:
    response = site.get(path, headers=BROWSER)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_unknown_api_path_is_a_404_for_changes_too(site: TestClient) -> None:
    response = site.post("/api/v1/nope", headers=BROWSER)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_real_api_routes_still_work(site: TestClient) -> None:
    assert site.get("/healthz", headers=BROWSER).json() == {"status": "ok"}
    assert site.get("/api/v1/openapi.json", headers=BROWSER).json()["info"]["title"] == "Mizan 360"


def test_api_runs_without_a_frontend(make_settings: Callable[..., Settings]) -> None:
    client = TestClient(create_app(make_settings()))
    assert client.get("/healthz").status_code == 200
    assert client.get("/", headers=BROWSER).status_code == 404


def test_wrong_frontend_folder_stops_the_app_at_startup(
    tmp_path: Path, make_settings: Callable[..., Settings]
) -> None:
    with pytest.raises(RuntimeError, match="does not exist"):
        create_app(make_settings(frontend_dir=tmp_path / "missing"))
