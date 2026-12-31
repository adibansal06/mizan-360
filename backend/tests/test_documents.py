"""Upload, find, open and retry documents (PRODUCT_REQUIREMENTS §3 nos. 1 and 11)."""

import asyncio
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from mizan import documents, pdf, worker
from mizan.ai import Ai
from mizan.auth import ClientApp
from mizan.db import scope_to_org
from mizan.documents import MAX_FILE_BYTES
from mizan.logging import configure_logging
from mizan.models import AuditEvent, Document, Job, Org
from mizan.policy import Role
from tests.conftest import as_app, csrf, log_in
from tests.pdfs import INVOICE_TEXT, locked_pdf, make_pdf
from tests.test_isolation import add_user

URL = "/api/v1/documents"
PDF = make_pdf()

pytestmark = pytest.mark.usefixtures("users")


def upload(
    client: TestClient, data: bytes = PDF, doc_type: str = "invoice", name: str = "scan.pdf"
) -> Any:
    return client.post(
        URL,
        files={"file": (name, data, "application/pdf")},
        data={"doc_type": doc_type},
        headers=csrf(client),
    )


def error_code(response: Any) -> str:
    code: str = response.json()["error"]["code"]
    return code


@pytest.fixture
def clerk(client: TestClient) -> TestClient:
    log_in(client, "clerk")
    return client


@pytest.fixture
def stranger(app: FastAPI, clerk: TestClient, owner_engine: Engine) -> TestClient:
    """A user of another client, in their own browser."""
    with Session(owner_engine) as db, db.begin():
        other = Org(name="Riverbend")
        db.add(other)
        db.flush()
        other_id = other.id
    add_user(owner_engine, other_id, "stranger", Role.CLERK)
    browser = TestClient(app)
    log_in(browser, "stranger")
    return browser


def run_worker(app: FastAPI) -> None:
    """Without an API key, so a document ends as `failed` after its pages are saved."""
    while worker.run_once(app.state.engine, worker.job_types(Ai())):
        pass


def count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return conn.scalar(text(f"SELECT count(*) FROM {table}")) or 0  # noqa: S608 - fixed names


# ---- Upload ----


def test_upload_saves_file_document_and_job_together(
    clerk: TestClient, owner_engine: Engine
) -> None:
    response = upload(clerk, name="July invoice.pdf")
    assert response.status_code == 202, response.text
    body = response.json()
    assert (body["already_uploaded"], body["type_mismatch"]) == (False, False)
    document = body["document"]
    assert document["doc_type"] == body["requested_type"] == "invoice"
    assert (document["status"], document["failure_reason"]) == ("uploaded", None)
    assert (document["file_name"], document["page_count"]) == ("July invoice.pdf", 1)
    assert (document["document_number"], document["vendor_name"]) == (None, None)
    with Session(owner_engine) as db:
        job = db.scalars(select(Job)).one()
        assert (job.type, job.payload) == ("ingest", {"document_id": document["id"]})
        event = db.scalars(select(AuditEvent).where(AuditEvent.entity_type == "document")).one()
        assert (event.action, str(event.entity_id)) == ("document.uploaded", document["id"])
        assert event.actor_user_id is not None
        assert "July" not in str(event.after)
    detail = clerk.get(f"{URL}/{document['id']}").json()
    assert {name: detail[name] for name in document} == document


def test_nothing_is_saved_if_the_job_cannot_be(
    clerk: TestClient, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object, **kwargs: object) -> None:
        raise RuntimeError

    monkeypatch.setattr("mizan.jobs.enqueue", broken)
    assert upload(clerk).status_code == 500
    assert count(owner_engine, "documents") == count(owner_engine, "document_blobs") == 0


@pytest.mark.parametrize(
    ("data", "status", "code"),
    [
        (b"MZ\x90\x00 this program cannot be run in DOS mode", 415, "unsupported_file"),
        (b"", 415, "unsupported_file"),
        (b"\x89PNG\r\n\x1a\n" + b"0" * 100, 422, "damaged_file"),
        (b"\xff\xd8\xff\xe0" + b"0" * 100, 422, "damaged_file"),
        (PDF + b" " * (MAX_FILE_BYTES - len(PDF) + 1), 413, "too_large"),
        (make_pdf([INVOICE_TEXT] * 21), 422, "too_many_pages"),
        (locked_pdf("secret"), 422, "password_protected"),
        (PDF[: len(PDF) // 2], 422, "damaged_file"),
    ],
    ids=lambda value: None if isinstance(value, bytes) else str(value),
)
def test_refused_files(
    clerk: TestClient, owner_engine: Engine, data: bytes, status: int, code: str
) -> None:
    response = upload(clerk, data, name="invoice.pdf")  # the name always claims to be a PDF
    assert (response.status_code, error_code(response)) == (status, code)
    assert count(owner_engine, "documents") == count(owner_engine, "jobs") == 0


def test_a_file_of_exactly_the_limit_is_accepted(clerk: TestClient) -> None:
    assert upload(clerk, PDF + b" " * (MAX_FILE_BYTES - len(PDF))).status_code == 202


def test_credit_notes_are_refused_for_now(clerk: TestClient) -> None:
    response = upload(clerk, doc_type="credit_note")
    assert (response.status_code, error_code(response)) == (422, "credit_note_not_supported")
    assert error_code(upload(clerk, doc_type="banana")) == "validation_error"


@pytest.mark.parametrize(
    ("sent", "kept"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\bill.pdf", "bill.pdf"),
        ("बिल ₹.pdf", "बिल ₹.pdf"),
        ("x" * 400 + ".pdf", "x" * 200),
        ("..", "document.pdf"),
        ("/", "document.pdf"),
    ],
)
def test_the_file_name_is_only_a_label(clerk: TestClient, sent: str, kept: str) -> None:
    document = upload(clerk, name=sent).json()["document"]
    assert document["file_name"] == kept
    file = clerk.get(f"{URL}/{document['id']}/file")
    assert (file.status_code, file.content) == (200, PDF)


def test_control_characters_are_removed_from_the_label() -> None:
    assert documents.label("a\tb\x00\x1b[31m\r\nX: y.pdf") == "ab[31mX: y.pdf"
    assert documents.label("\ud800.pdf") == "document.pdf"  # half a character; can't be stored
    assert documents.label(None) == "document.pdf"


# ---- The same file again ----


def test_same_file_and_type_is_already_uploaded(clerk: TestClient, owner_engine: Engine) -> None:
    first = upload(clerk).json()["document"]
    again = upload(clerk, name="other name.pdf")
    assert again.status_code == 200
    assert again.json() == {
        "document": first,
        "already_uploaded": True,
        "type_mismatch": False,
        "requested_type": "invoice",
    }
    assert count(owner_engine, "documents") == count(owner_engine, "jobs") == 1


def test_same_file_with_another_type_lets_the_person_choose(
    clerk: TestClient, owner_engine: Engine
) -> None:
    first = upload(clerk).json()["document"]
    again = upload(clerk, doc_type="purchase_order")
    assert again.status_code == 200
    body = again.json()
    assert (body["already_uploaded"], body["type_mismatch"]) == (True, True)
    assert (body["document"]["doc_type"], body["requested_type"]) == ("invoice", "purchase_order")
    assert body["document"] == first  # nothing changed by itself
    assert count(owner_engine, "documents") == count(owner_engine, "jobs") == 1


def test_two_uploads_at_the_same_moment_make_one_document(
    app: FastAPI, clerk: TestClient, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    together = threading.Barrier(2, timeout=20)

    real = documents._save

    def save_together(*args: Any) -> Any:
        together.wait()  # both files are checked, and neither is saved yet
        return real(*args)

    monkeypatch.setattr(documents, "_save", save_together)
    with ThreadPoolExecutor(2) as pool:
        sent = [pool.submit(upload, clerk) for _ in range(2)]
        responses = [future.result(timeout=30) for future in sent]
    assert sorted(r.status_code for r in responses) == [200, 202]
    assert len({r.json()["document"]["id"] for r in responses}) == 1
    assert count(owner_engine, "documents") == count(owner_engine, "jobs") == 1
    assert count(owner_engine, "document_blobs") == 1


def test_pdfs_are_opened_one_at_a_time(clerk: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each may use 512 MB, and the server has little to spare."""
    now_open, most = 0, 0

    def slow(data: bytes) -> int:
        nonlocal now_open, most
        now_open += 1
        most = max(most, now_open)
        time.sleep(0.2)
        now_open -= 1
        return 1

    monkeypatch.setattr(pdf, "count_pages", slow)
    files = [make_pdf([f"{INVOICE_TEXT} {n}"]) for n in range(3)]
    with ThreadPoolExecutor(3) as pool:
        responses = list(pool.map(lambda data: upload(clerk, data), files))
    assert [r.status_code for r in responses] == [202] * 3
    assert most == 1


def test_another_client_gets_its_own_document_and_learns_nothing(
    clerk: TestClient, stranger: TestClient, owner_engine: Engine
) -> None:
    ours = upload(clerk).json()["document"]
    response = upload(stranger, doc_type="purchase_order")
    assert response.status_code == 202
    assert response.json()["already_uploaded"] is response.json()["type_mismatch"] is False
    assert response.json()["document"]["id"] != ours["id"]
    assert count(owner_engine, "documents") == count(owner_engine, "jobs") == 2


# ---- Another client's documents ----


@pytest.mark.parametrize("path", ["", "/file", "/pages/1/image", "/retry"])
def test_another_clients_document_looks_like_one_that_does_not_exist(
    app: FastAPI, clerk: TestClient, stranger: TestClient, path: str
) -> None:
    document = upload(clerk).json()["document"]["id"]
    run_worker(app)
    for caller, wanted in ((stranger, document), (clerk, str(uuid4()))):
        method = "POST" if path == "/retry" else "GET"
        response = caller.request(method, f"{URL}/{wanted}{path}", headers=csrf(caller))
        assert (response.status_code, error_code(response)) == (404, "not_found")
    assert stranger.get(URL).json() == {"items": [], "next_cursor": None, "total": 0}


@pytest.mark.parametrize("table", ["document_blobs", "document_pages"])
def test_another_client_cannot_link_to_a_document(
    clerk: TestClient, stranger: TestClient, app: FastAPI, owner_engine: Engine, table: str
) -> None:
    document = upload(clerk).json()["document"]["id"]
    with owner_engine.connect() as conn:
        other = conn.scalar(text("SELECT id FROM orgs WHERE name = 'Riverbend'"))
    add = {
        "document_blobs": "INSERT INTO document_blobs (document_id, content) VALUES (:id, 'x')",
        "document_pages": "INSERT INTO document_pages (document_id, page_no, text,"
        " text_source, words, image) VALUES (:id, 9, '', 'file', '[]', 'x')",
    }
    with Session(app.state.engine) as db:
        scope_to_org(db, other)
        with pytest.raises(IntegrityError, match="documents"):
            db.execute(text(add[table]), {"id": document})


# ---- Opening ----


def test_original_file_and_page_image(app: FastAPI, clerk: TestClient) -> None:
    document = upload(clerk, name="a;b ₹.pdf").json()["document"]["id"]
    assert clerk.get(f"{URL}/{document}/pages/1/image").status_code == 404  # not read yet
    run_worker(app)
    file = clerk.get(f"{URL}/{document}/file")
    assert (file.content, file.headers["content-type"]) == (PDF, "application/pdf")
    assert file.headers["content-disposition"].endswith("a%3Bb%20%E2%82%B9.pdf")
    assert file.headers["content-disposition"].startswith("attachment;")
    image = clerk.get(f"{URL}/{document}/pages/1/image")
    assert image.content.startswith(b"\x89PNG")
    for response in (file, image):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "private, no-store"
    assert clerk.get(f"{URL}/{document}/pages/2/image").status_code == 404
    for page in ("0", "99999999999", "x"):
        assert clerk.get(f"{URL}/{document}/pages/{page}/image").status_code == 422


# ---- Retry ----


def test_retry_after_a_failure(app: FastAPI, clerk: TestClient, owner_engine: Engine) -> None:
    document = upload(clerk, make_pdf([""])).json()["document"]["id"]
    run_worker(app)
    failed = clerk.get(f"{URL}/{document}").json()
    assert (failed["status"], failed["failure_reason"]) == ("failed", "unreadable_scan")
    assert clerk.get(f"{URL}/{document}/file").status_code == 200  # the file is safe

    first = clerk.post(f"{URL}/{document}/retry", headers=csrf(clerk))
    assert first.status_code == 202
    assert (first.json()["status"], first.json()["failure_reason"]) == ("uploaded", None)
    second = clerk.post(f"{URL}/{document}/retry", headers=csrf(clerk))
    assert (second.status_code, error_code(second)) == (409, "not_failed")
    with Session(owner_engine) as db:
        job = db.scalars(select(Job)).one()
        assert (job.status, job.attempts, job.max_attempts) == ("queued", 1, 6)
        retried = select(AuditEvent).where(AuditEvent.action == "document.retried")
        assert len(db.scalars(retried).all()) == 1


# ---- The list ----


def add_rows(engine: Engine, username: str, rows: list[dict[str, Any]]) -> list[str]:
    """Documents as they will look once Part 2 fills in the number and the name. Oldest first."""
    ids = []
    with Session(engine) as db, db.begin():
        org_id = db.scalar(text("SELECT org_id FROM users WHERE username = :u"), {"u": username})
        start = db.scalar(text("SELECT now() - interval '1 day'"))
        for n, row in enumerate(rows):
            values = {"doc_type": "invoice", "created_at": start, **row}
            document = Document(
                org_id=org_id,
                sha256=f"{n:064}",
                file_name="x.pdf",
                byte_size=1,
                page_count=1,
                **values,
            )
            db.add(document)
            db.flush()
            ids.append(str(document.id))
    return ids


def listed(client: TestClient, **params: Any) -> list[str]:
    response = client.get(URL, params=params)
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def test_pages_are_newest_first_and_complete(clerk: TestClient, owner_engine: Engine) -> None:
    ids = add_rows(owner_engine, "clerk", [{} for _ in range(7)])  # all at the same instant
    newest = upload(clerk).json()["document"]["id"]
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = clerk.get(URL, params=params).json()
        seen += [item["id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen[0] == newest
    assert len(seen) == 8
    assert set(seen) == {*ids, newest}


def test_a_full_last_page_has_no_next_cursor(clerk: TestClient, owner_engine: Engine) -> None:
    add_rows(owner_engine, "clerk", [{} for _ in range(3)])
    assert clerk.get(URL, params={"limit": 3}).json()["next_cursor"] is None


def test_search_finds_a_record_that_is_not_on_the_first_page(
    clerk: TestClient, owner_engine: Engine
) -> None:
    rows: list[dict[str, Any]] = [{"document_number": "UB-7724", "vendor_name": "Udaharan Ltd."}]
    rows += [{"document_number": f"X-{n}", "vendor_name": "Other"} for n in range(60)]
    wanted = add_rows(owner_engine, "clerk", rows)[0]
    with owner_engine.begin() as conn:
        conn.execute(
            text("UPDATE documents SET created_at = created_at - interval '9 days' WHERE id = :i"),
            {"i": wanted},
        )
    assert wanted not in listed(clerk)
    for search in ("UB-7724", "ub-77", "udaharan", "  Udaharan Ltd. "):
        assert listed(clerk, q=search) == [wanted], search
    assert listed(clerk, q="nothing like this") == []


@pytest.mark.parametrize(
    ("typed", "expected"),
    [("%", 0), ("_", 1), ("50%", 2), ("a_c", 1), ("/", 3), ("\\", 4), ("'", 5)],
)
def test_wildcards_are_ordinary_characters(
    clerk: TestClient, owner_engine: Engine, typed: str, expected: int
) -> None:
    numbers = ["abc", "a_c", "50% off", "INV/7", "a\\b", "O'Neil", "500"]
    ids = add_rows(owner_engine, "clerk", [{"document_number": number} for number in numbers])
    # "%" matches only the name that contains it.
    assert listed(clerk, q=typed) == [ids[expected if typed != "%" else 2]]


def test_filters_combine_with_search(clerk: TestClient, owner_engine: Engine) -> None:
    failed = {"status": "failed", "failure_reason": "no_text_layer"}
    ids = add_rows(
        owner_engine,
        "clerk",
        [
            {"document_number": "A-1"},
            {"document_number": "A-2", **failed},
            {"document_number": "A-3", "doc_type": "purchase_order", **failed},
            {"document_number": "B-4", "doc_type": "purchase_order", **failed},
        ],
    )
    assert set(listed(clerk, status="failed")) == {ids[1], ids[2], ids[3]}
    assert set(listed(clerk, doc_type="purchase_order")) == {ids[2], ids[3]}
    assert listed(clerk, q="a-", doc_type="purchase_order", status="failed") == [ids[2]]


def test_search_never_returns_another_clients_record(
    clerk: TestClient, stranger: TestClient, owner_engine: Engine
) -> None:
    [theirs] = add_rows(owner_engine, "stranger", [{"document_number": "UB-7724"}])
    assert listed(clerk, q="UB-7724") == []
    assert listed(stranger, q="UB-7724") == [theirs]


@pytest.mark.parametrize(
    "params",
    [
        {"cursor": "nonsense"},
        {"cursor": "4pyT"},
        {"limit": 0},
        {"limit": 101},
        {"status": "lost"},
        {"doc_type": "banana"},
        {"q": "a\x00b"},
        {"q": "x" * 101},
    ],
    ids=str,
)
def test_bad_list_parameters_are_422(clerk: TestClient, params: dict[str, Any]) -> None:
    assert clerk.get(URL, params=params).status_code == 422


# ---- Client apps ----


def test_a_client_app_can_upload_and_read(
    client: TestClient, owner_engine: Engine, use_key: Callable[..., ClientApp]
) -> None:
    with owner_engine.connect() as conn:
        org_id: UUID = conn.scalars(text("SELECT id FROM orgs")).one()
    use_key(org_id)
    sent = client.post(
        URL, files={"file": ("a.pdf", PDF)}, data={"doc_type": "invoice"}, headers=as_app()
    )
    assert sent.status_code == 202
    listing = client.get(URL, headers=as_app()).json()
    assert [item["id"] for item in listing["items"]] == [sent.json()["document"]["id"]]
    with Session(owner_engine) as db:
        event = db.scalars(select(AuditEvent)).one()
        assert (event.action, event.actor_user_id) == ("document.uploaded", None)


# ---- Protecting the server ----


def send_raw(app: FastAPI, path: str, chunk: bytes, chunks: int, length: str | None) -> Any:
    """Send a body piece by piece, without logging in. Returns the status, the error code and how
    many pieces the server took."""
    taken = 0
    replies: list[Any] = []

    async def receive() -> dict[str, Any]:
        nonlocal taken
        taken += 1
        return {"type": "http.request", "body": chunk, "more_body": taken < chunks}

    async def send(message: Any) -> None:
        replies.append(message)

    headers = [(b"content-type", b"multipart/form-data; boundary=x")]
    if length is not None:
        headers.append((b"content-length", length.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "scheme": "http",
        "headers": headers,
        "server": ("test", 80),
        "client": ("test", 1),
    }
    asyncio.run(app(scope, receive, send))
    body = b"".join(m.get("body", b"") for m in replies if m["type"] == "http.response.body")
    return replies[0]["status"], body.decode(), taken


@pytest.mark.parametrize("length", [None, "10", "nonsense"], ids=["missing", "false", "invalid"])
def test_an_oversized_body_is_stopped_while_it_arrives(app: FastAPI, length: str | None) -> None:
    part = b'--x\r\nContent-Disposition: form-data; name="file"; filename="a"\r\n\r\n'
    status, body, taken = send_raw(app, URL, part + b"0" * 1_000_000, 1000, length)
    assert status == 413
    assert '"code":"too_large"' in body
    assert taken <= 17  # not the whole gigabyte


def test_a_declared_oversized_body_is_refused_before_it_is_read(app: FastAPI) -> None:
    status, body, taken = send_raw(app, URL, b"0" * 1000, 10, str(10**9))
    assert (status, taken) == (413, 0)
    assert '"code":"too_large"' in body


def test_other_routes_have_a_much_smaller_limit(app: FastAPI) -> None:
    status, _, taken = send_raw(app, "/api/v1/auth/login", b"0" * 100_000, 1000, None)
    assert status == 413
    assert taken <= 11


def test_reading_pdfs_does_not_hold_up_other_requests(
    app: FastAPI, clerk: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Twenty slow PDFs at once: more than the database pool (15) has connections."""
    release = threading.Event()
    reading = 0

    def slow(data: bytes) -> int:
        nonlocal reading
        reading += 1
        release.wait(6)  # not longer, or a server that is held up would hang this test
        return 1

    monkeypatch.setattr(pdf, "count_pages", slow)
    with ThreadPoolExecutor(20) as pool:
        sent = [pool.submit(upload, clerk, make_pdf([f"{INVOICE_TEXT} {n}"])) for n in range(20)]
        try:
            deadline = time.monotonic() + 10
            while reading == 0 and time.monotonic() < deadline:
                time.sleep(0.05)
            time.sleep(1)  # let the others reach the queue for the reader
            started = time.monotonic()
            for _ in range(5):
                assert clerk.get(URL).status_code == 200
            assert time.monotonic() - started < 3
            assert reading <= 2
        finally:
            release.set()
        assert {future.result(timeout=60).status_code for future in sent} == {202}


def test_logs_hold_no_file_name_and_no_text(
    app: FastAPI, clerk: TestClient, owner_engine: Engine, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    upload(clerk, name="Sharma-Traders.pdf")
    upload(clerk, PDF[:500], name="Sharma-Traders.pdf")
    clerk.get(URL, params={"q": "Sharma"})
    run_worker(app)
    captured = capsys.readouterr()
    assert "job_failed" in captured.out  # no API key
    for secret in ("Sharma", "Example Traders"):
        assert secret not in captured.out + captured.err
    with owner_engine.connect() as conn:
        assert "Sharma" not in str(conn.execute(text("SELECT payload, last_error FROM jobs")).all())
