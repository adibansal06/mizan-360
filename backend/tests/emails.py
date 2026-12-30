"""Helpers for the tests of emails to a vendor. Nothing here can reach Gmail or an AI."""

from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from mizan import worker
from mizan.llm import LLMRequest
from tests.ai import answered, make_ai
from tests.conftest import csrf

URL = "/api/v1/documents"
VENDORS = "/api/v1/vendors"
ADDRESS = "accounts@kalpanik.example"

GOOD = (
    "We have compared invoice {invoice} with purchase order {order}. On line 1 the invoice has a"
    " quantity of 120, and 100 were accepted. The details are below.\n\nCould you please send us a"
    " corrected invoice?"
)


def said(text_: str) -> Any:
    return answered({"text": text_})


def seen(client: TestClient, invoice: str) -> Any:
    response = client.get(f"{URL}/{invoice}/emails")
    assert response.status_code == 200, response.text
    return response.json()


def contacts(client: TestClient, invoice: str) -> str:
    vendor = client.get(f"{URL}/{invoice}/vendor").json()["vendor"]["id"]
    return f"{VENDORS}/{vendor}/contacts"


def add_contact(client: TestClient, invoice: str, email: str = ADDRESS) -> Any:
    return client.post(contacts(client, invoice), json={"email": email}, headers=csrf(client))


def start(client: TestClient, invoice: str, **changes: Any) -> Any:
    found = seen(client, invoice)
    ids = [each["id"] for each in found["recipients"]]
    body = {"run_id": found["run_id"], "contact_id": ids[0] if ids else None, **changes}
    return client.post(f"{URL}/{invoice}/emails", json=body, headers=csrf(client))


def change(client: TestClient, invoice: str, email: Any, **changes: Any) -> Any:
    body = {"version": email["version"], **changes}
    return client.patch(f"{URL}/{invoice}/emails/{email['id']}", json=body, headers=csrf(client))


def work(engine: Engine, *steps: Any, **changes: Any) -> list[LLMRequest]:
    """The worker, until nothing is left. Gives what the AI was asked."""
    ai, provider = make_ai(*steps, **changes)
    types = worker.job_types(ai)
    while True:
        with engine.begin() as conn:
            conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
        if not worker.run_once(engine, types):
            return provider.requests


def all_text(request: LLMRequest) -> str:
    return "\n".join([request.system, *(getattr(part, "text", "") for part in request.content)])
