"""Policy documents: cut into sections, loaded for one client, and embedded by a job."""

import json
import shutil
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import Session

from mizan import jobs, policies, worker
from mizan.ai import Ai
from mizan.chunks import cut
from mizan.db import scope_to_org
from mizan.embeddings import KIND, Embedder
from mizan.external import CallFailed
from mizan.logging import configure_logging
from mizan.models import (
    ChunkEmbedding,
    Document,
    EmbeddingCall,
    TextChunk,
    Vendor,
    VendorIdentifier,
)
from mizan.pdf import Line, read_lines
from mizan.policies import read_folder
from mizan.policy import Role
from tests.conftest import TEST_ORG, log_in
from tests.embeddings import make_embedder, pointing, result
from tests.test_documents import URL, error_code, upload
from tests.test_isolation import add_org
from tests.test_policy_documents import POLICIES, documents, sections

FILES = {file.file_name: file for file in read_folder(POLICIES)}
GSTIN = "06ZQDCU0000D1ZN"  # printed in the supply agreement

# ---- Sections ----


@pytest.mark.parametrize("name", FILES)
def test_one_chunk_is_one_section_on_its_page(name: str) -> None:
    found = {(s.page_no, s.heading): s.text for s in cut(read_lines(FILES[name].content))}
    expected = sections(name)  # read in another way
    assert {place: " ".join(words.split()) for place, words in found.items()} == expected
    for words in found.values():
        for running in ("Synthetic demo document", "Page 1 of", "Page 2 of", "Don't use it"):
            assert running not in words


def test_the_same_pdf_always_gives_the_same_chunks() -> None:
    content = FILES["policy-v2.pdf"].content
    assert cut(read_lines(content)) == cut(read_lines(content))


def line(text: str, page_no: int = 1, paragraph: int = 1, **look: Any) -> Line:
    values: dict[str, Any] = {"size": 10.0, "bold": False, "top": 0.5, "bottom": 0.52} | look
    return Line(page_no, paragraph, text, **values)


def test_a_section_never_crosses_a_page() -> None:
    cut_up = cut(
        [
            line("1. Price", size=12.0, bold=True),
            line("First page,"),
            line("same paragraph."),
            line("Second page.", page_no=2),
            line("Next paragraph.", page_no=2, paragraph=2),
        ]
    )
    assert [(s.page_no, s.heading, s.text) for s in cut_up] == [
        (1, "1. Price", "First page, same paragraph."),
        (2, "1. Price", "Second page.\nNext paragraph."),
    ]


def test_headers_and_footers_are_left_out_but_text_near_the_edge_stays() -> None:
    top: dict[str, Any] = {"top": 0.01, "bottom": 0.03}
    bottom: dict[str, Any] = {"top": 0.97, "bottom": 0.99}
    lines = [
        line("Our Company Ltd", **top),
        line("1. Price", size=12.0, bold=True),
        line("Some words of the section itself."),
        line("The last line of a full page.", **bottom),
        line("small print", size=7.0, **bottom),
        line("Page 1", **bottom),
        line("Our Company Ltd", page_no=2, **top),
        line("More.", page_no=2),
        line("Page 2", page_no=2, **bottom),
    ]
    assert [s.text for s in cut(lines)] == [
        "Some words of the section itself. The last line of a full page.",
        "More.",
    ]


# ---- Loading ----


@pytest.fixture
def db(queue: Engine) -> Any:
    with Session(queue) as session:
        scope_to_org(session, TEST_ORG)
        yield session


def load(engine: Engine, *names: str, org_id: UUID = TEST_ORG) -> list[bool]:
    with Session(engine) as db, db.begin():
        scope_to_org(db, org_id)
        return [policies.add(db, org_id, FILES[name]) for name in names or FILES]


def work(engine: Engine, embedder: Embedder, times: int = 20, ai: Ai | None = None) -> None:
    """The worker, without waiting between two attempts."""
    for _ in range(times):
        with engine.begin() as conn:
            conn.execute(text("UPDATE jobs SET run_after = now() WHERE status = 'queued'"))
        if not worker.run_once(engine, worker.job_types(ai or Ai(), embedder=embedder)):
            return


def test_every_section_keeps_where_it_comes_from(queue: Engine, db: Session) -> None:
    load(queue)
    found = db.scalars(select(TextChunk)).all()
    assert len(found) == sum(len(sections(d["file"])) for d in documents())
    [price] = [c for c in found if c.heading == "4. Price" and c.document_version == 1]
    assert price.title == "Procurement and Invoice Matching Policy"
    assert (price.page_no, price.vendor_id) == (1, None)
    assert (price.valid_from, price.valid_to) == (date(2025, 4, 1), date(2026, 3, 31))
    assert "₹200.00 per unit" in price.text


def test_the_agreement_belongs_to_the_vendor_whose_gstin_it_prints(
    queue: Engine, db: Session
) -> None:
    load(queue)
    vendor = db.scalars(select(Vendor)).one()  # new, so a person must still confirm it
    assert (vendor.name, vendor.status) == ("Udaharan Bearings Pvt. Ltd.", "unverified")
    assert GSTIN in db.scalars(select(VendorIdentifier.value)).all()
    with_vendor = db.scalars(select(TextChunk).where(TextChunk.vendor_id.is_not(None))).all()
    assert {(c.title, c.vendor_id) for c in with_vendor} == {
        (FILES["supply-agreement-v04.pdf"].title, vendor.id)
    }


def test_a_known_vendor_is_used(queue: Engine, db: Session) -> None:
    vendor = Vendor(name="Known before")
    db.add(vendor)
    db.flush()
    db.add(VendorIdentifier(vendor_id=vendor.id, kind="gstin", value=GSTIN))
    db.commit()
    load(queue)
    assert db.scalars(select(Vendor.name)).all() == ["Known before"]


def test_loading_again_changes_nothing_and_sends_nothing(queue: Engine, db: Session) -> None:
    everything = "SELECT (SELECT count(*) FROM documents), (SELECT count(*) FROM text_chunks),"
    everything += " (SELECT count(*) FROM jobs), (SELECT count(*) FROM audit_events),"
    everything += " (SELECT count(*) FROM chunk_embeddings), (SELECT count(*) FROM vendors)"
    embedder, fake = make_embedder()
    assert load(queue) == [True] * 5
    work(queue, embedder)
    before = db.execute(text(everything)).one()
    db.commit()
    assert load(queue) == [False] * 5
    work(queue, embedder)
    assert db.execute(text(everything)).one() == before
    assert before[1] == before[4] == len(fake.texts)
    assert len(fake.requests) == 5  # one call for each document


@pytest.mark.parametrize("wrong", ["changed", "missing"])
def test_a_wrong_file_stops_everything(tmp_path: Path, wrong: str) -> None:
    folder = tmp_path / "policies"
    shutil.copytree(POLICIES, folder)
    file = folder / "payment-terms.pdf"
    if wrong == "changed":
        file.write_bytes(file.read_bytes() + b"\n")
    else:
        file.unlink()
    with pytest.raises(SystemExit, match=r"payment-terms\.pdf.*Nothing was loaded"):
        read_folder(folder)


def test_a_file_outside_the_folder_is_never_read(tmp_path: Path) -> None:
    listed = json.loads((POLICIES / "manifest.json").read_text("utf-8"))
    listed["documents"] = [listed["documents"][0] | {"file": "../secret.pdf"}]
    (tmp_path / "secret.pdf").write_bytes(b"x")
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "manifest.json").write_text(json.dumps(listed), "utf-8")
    with pytest.raises(SystemExit, match="missing"):
        read_folder(tmp_path / "in")


# ---- The job ----


def calls(db: Session) -> list[tuple[Any, ...]]:
    rows = db.execute(
        select(EmbeddingCall.status, EmbeddingCall.cost_usd, EmbeddingCall.is_worst_case).order_by(
            EmbeddingCall.created_at
        )
    )
    return [tuple(row) for row in rows]


def test_each_embedding_says_how_it_was_made_and_each_call_what_it_cost(
    queue: Engine, db: Session, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging("DEBUG")
    load(queue, "payment-terms.pdf")
    embedder, fake = make_embedder()
    work(queue, embedder)
    made = db.scalars(select(ChunkEmbedding)).all()
    assert {(e.model, e.dimensions, e.text_format) for e in made} == {tuple(KIND)}
    assert fake.texts[1].startswith("title: Payment Terms: 2. Due date | text: The due date is")
    assert calls(db) == [("ok", Decimal("0.000012"), False)]  # 60 tokens
    assert db.scalars(select(EmbeddingCall.texts)).all() == [6]
    output = capsys.readouterr()
    assert "external_call" in output.out
    assert "due date" not in (output.out + output.err).lower()


def test_the_same_text_is_not_sent_twice(queue: Engine, db: Session) -> None:
    """The next version of a policy, with one section changed."""
    embedder, fake = make_embedder()
    load(queue, "payment-terms.pdf")
    work(queue, embedder)
    db.execute(
        text(
            "INSERT INTO documents (doc_type, sha256, file_name, byte_size, page_count)"
            " VALUES ('policy', 'v2', 'x', 1, 1)"
        )
    )
    document = db.scalars(select(Document).where(Document.sha256 == "v2")).one()
    for old in db.scalars(select(TextChunk).order_by(TextChunk.position)).all():
        db.add(
            TextChunk(
                document_id=document.id, chunker_version=old.chunker_version, title=old.title,
                position=old.position, page_no=1, heading=old.heading, document_version=2,
                text="New words." if old.position == 3 else old.text, valid_from=old.valid_from,
            )
        )  # fmt: skip
    key = policies.job_key(document.id)
    payload = {"document_id": str(document.id)}
    jobs.enqueue(db, policies.JOB, payload, org_id=TEST_ORG, key=key)
    db.commit()
    work(queue, embedder)
    assert [len(request.texts) for request in fake.requests] == [6, 1]
    assert "New words." in fake.texts[-1]
    assert db.scalar(text("SELECT count(*) FROM chunk_embeddings")) == 12
    same = "SELECT count(DISTINCT embedding::text) = 1 AND count(*) = 2 FROM chunk_embeddings"
    grouped = db.scalars(text(f"{same} GROUP BY text_hash ORDER BY 1")).all()
    assert grouped == [False, False, *[True] * 5]


def job(db: Session) -> tuple[Any, ...]:
    db.commit()
    row = db.execute(
        text("SELECT status, last_error, run_after > now() + interval '14 minutes' FROM jobs")
    ).one()
    return tuple(row)


def test_if_google_is_down_it_is_done_later(queue: Engine, db: Session) -> None:
    down = CallFailed("server_error", billed=False)
    embedder, _ = make_embedder(*[down] * 5)
    load(queue, "payment-terms.pdf")
    work(queue, embedder, times=5)
    assert job(db) == ("queued", None, True)  # a quarter of an hour, then five more attempts
    assert calls(db) == [("server_error", 0, False)] * 5
    work(queue, embedder)
    assert job(db)[0] == "done"
    assert db.scalar(text("SELECT count(*) FROM chunk_embeddings")) == 6


@pytest.mark.parametrize("fault", ["timeout", "429", "500"])
def test_a_planned_fault_never_reaches_google(queue: Engine, db: Session, fault: str) -> None:
    embedder, fake = make_embedder(fault=f"embedding:{fault}")
    load(queue, "payment-terms.pdf")
    work(queue, embedder, times=1)
    assert fake.requests == [] and job(db)[0] == "queued"


def test_a_wrong_number_of_embeddings_saves_nothing(queue: Engine, db: Session) -> None:
    embedder, _ = make_embedder(result([pointing(0)]))
    load(queue, "payment-terms.pdf")
    work(queue, embedder, times=1)
    assert db.scalar(text("SELECT count(*) FROM chunk_embeddings")) == 0
    [(status, cost, is_worst_case)] = calls(db)
    assert status == "bad_answer" and cost > 0 and is_worst_case


def test_without_a_key_it_waits_until_the_worker_starts_with_one(
    queue: Engine, db: Session
) -> None:
    load(queue, "payment-terms.pdf")
    work(queue, Embedder())
    assert job(db)[:2] == ("failed", "ai_not_configured")
    assert policies.retry_failed(queue) == 1
    work(queue, make_embedder()[0])
    assert job(db)[0] == "done"


@pytest.mark.parametrize("budget", ["daily_budget", "document_budget"])
def test_the_budgets_of_the_reading_ai_count_here_too(
    queue: Engine, db: Session, budget: str
) -> None:
    load(queue, "payment-terms.pdf")
    document_id = db.scalar(select(Document.id))
    db.execute(
        text(
            "INSERT INTO llm_calls (document_id, purpose, provider, model, prompt_version, status,"
            " cost_usd, is_worst_case, price_version)"
            " VALUES (:id, 'x', 'x', 'x', 'x', 'ok', 0.05, false, 'x')"
        ),
        {"id": document_id},
    )
    db.commit()
    embedder, fake = make_embedder(**{budget: Decimal("0.05")})
    work(queue, embedder, times=1)
    assert fake.requests == [] and job(db)[0] == "queued"


# ---- What the database itself refuses ----


def test_an_embedding_of_another_size_cannot_be_saved(queue: Engine, db: Session) -> None:
    load(queue, "payment-terms.pdf")
    chunk = db.scalar(select(TextChunk.id))
    add = text(
        "INSERT INTO chunk_embeddings (chunk_id, model, dimensions, text_format, text_hash,"
        " embedding) VALUES (:chunk, 'x', :said, 'x', 'x', CAST(:vector AS vector))"
    )
    vector = "[" + ",".join(["1"] * 1024) + "]"
    with pytest.raises(IntegrityError, match="ck_chunk_embeddings_dimensions"):
        db.execute(add, {"chunk": chunk, "said": 768, "vector": vector})
    db.rollback()
    with pytest.raises(Exception, match="expected 1024 dimensions"):
        db.execute(add, {"chunk": chunk, "said": 3, "vector": "[1,2,3]"})


@pytest.mark.parametrize("table", ["text_chunks", "chunk_embeddings"])
def test_a_section_and_its_embedding_never_change(db: Session, table: str) -> None:
    for change in (f"UPDATE {table} SET created_at = now()", f"DELETE FROM {table}"):  # noqa: S608
        with pytest.raises(ProgrammingError, match="permission denied"):
            db.execute(text(change))
        db.rollback()


def test_two_clients_each_have_their_own(queue: Engine, owner_engine: Engine) -> None:
    other = add_org(owner_engine, "Other")
    load(queue, "payment-terms.pdf")
    assert load(queue, "payment-terms.pdf", org_id=other) == [True]
    embedder, fake = make_embedder()
    work(queue, embedder)
    assert len(fake.requests) == 2  # nothing of one client is looked up for another
    for org_id in (TEST_ORG, other):
        with Session(queue) as db:
            scope_to_org(db, org_id)
            for table in (TextChunk, ChunkEmbedding):
                assert set(db.scalars(select(table.org_id))) == {org_id}
                assert len(db.scalars(select(table.id)).all()) == 6


# ---- Not one of the documents that Mizan checks ----


def test_a_policy_is_not_listed_opened_or_uploaded_as_a_document(
    client: TestClient, users: dict[Role, UUID], owner_engine: Engine
) -> None:
    engine = client.app.state.engine  # type: ignore[attr-defined]
    with owner_engine.connect() as conn:
        org_id = conn.scalars(text("SELECT id FROM orgs")).one()
    load(engine, "payment-terms.pdf", org_id=org_id)
    with owner_engine.connect() as conn:
        document_id = conn.scalars(text("SELECT id FROM documents")).one()
    log_in(client, "clerk")
    assert client.get(URL).json()["items"] == []
    for path in ("", "/file", "/result", "/vendor"):
        assert client.get(f"{URL}/{document_id}{path}").status_code == 404
    refused = upload(client, FILES["payment-terms.pdf"].content)
    assert (refused.status_code, error_code(refused)) == (422, "policy_document")


def test_a_file_that_was_uploaded_as_an_invoice_is_not_taken_over(
    client: TestClient, users: dict[Role, UUID], owner_engine: Engine
) -> None:
    log_in(client, "clerk")
    assert upload(client, FILES["payment-terms.pdf"].content).status_code == 202
    with owner_engine.connect() as conn:
        org_id = conn.scalars(text("SELECT id FROM orgs")).one()
    with pytest.raises(SystemExit, match="uploaded before as another type"):
        load(client.app.state.engine, "payment-terms.pdf", org_id=org_id)  # type: ignore[attr-defined]
