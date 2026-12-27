"""The command that fills the local database with made-up readings (tests/local_data.py)."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan.config import Settings
from mizan.seed import seed
from tests.conftest import log_in
from tests.local_data import fill
from tests.reading import check_all
from tests.test_documents import URL

PASSWORD = "a-long-demo-password"


@pytest.fixture
def settings(
    owner_engine: Engine, make_settings: Callable[..., Settings], app_url: str
) -> Settings:
    with owner_engine.begin() as conn:
        conn.execute(text("TRUNCATE jobs, orgs, users, sessions, login_attempts CASCADE"))
    return make_settings(database_url=app_url, demo_password=PASSWORD)


def test_it_refuses_on_the_public_site(make_settings: Callable[..., Settings]) -> None:
    with pytest.raises(SystemExit, match="APP_ENV=demo"):  # before it opens the database
        fill(make_settings(app_env="demo"))


def test_it_needs_the_demo_client(settings: Settings) -> None:
    with pytest.raises(SystemExit, match=r"mizan\.seed"):
        fill(settings)


def test_one_client_gets_documents_that_open_and_are_matched(
    settings: Settings, client: TestClient, queue_engine: Engine, owner_engine: Engine
) -> None:
    seed(settings)
    assert len(fill(settings)) == 24
    assert fill(settings) == []  # safe to run again

    log_in(client, "clerk", PASSWORD)
    items = client.get(URL).json()["items"]
    assert len(items) == 24
    assert all(
        item["file_name"].startswith(("made-up reading, D", "made-up reading, X")) for item in items
    )
    first = f"{URL}/{items[0]['id']}"
    assert client.get(first).json()["check_status"] == "waiting"  # left to the real queue
    assert client.get(f"{first}/file").content.startswith(b"%PDF-")
    assert client.get(f"{first}/pages/1/image").content.startswith(b"\x89PNG")

    check_all(queue_engine)
    outcomes = {
        item["file_name"].removeprefix("made-up reading, "): client.get(
            f"{URL}/{item['id']}/result"
        ).json()["run"]["outcome"]
        for item in items
        if item["doc_type"] == "invoice"
    }
    assert outcomes == {
        "D01 invoice.pdf": "NEEDS_REVIEW",  # the vendor isn't confirmed; nothing else is wrong
        "D04 invoice.pdf": "MISMATCH",
        "D05 invoice.pdf": "NEEDS_REVIEW",
        "D13 invoice-1.pdf": "NEEDS_REVIEW",
        "D13 invoice-2.pdf": "MISMATCH",
        "D20 invoice.pdf": "NEEDS_REVIEW",  # MISMATCH once its vendor is confirmed
        "X01 invoice.pdf": "NEEDS_REVIEW",
        "X02 invoice.pdf": "NEEDS_REVIEW",
    }

    with owner_engine.connect() as conn:  # nobody can take these for answers of an AI
        calls = text("SELECT DISTINCT provider, model, prompt_version, cost_usd FROM llm_calls")
        assert [tuple(row) for row in conn.execute(calls)] == [("made-up",) * 3 + (0,)]
        models = text("SELECT DISTINCT model, prompt_version FROM extraction_runs")
        assert [tuple(row) for row in conn.execute(models)] == [("made-up", "made-up")]

    log_in(client, "riverbend", PASSWORD)
    assert client.get(URL).json()["items"] == []


@pytest.fixture
def queue_engine(client: TestClient) -> Engine:
    engine: Engine = client.app.state.engine  # type: ignore[attr-defined]
    return engine
