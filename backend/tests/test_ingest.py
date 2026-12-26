"""Reading PDFs, and the ingest job that saves each page's text and image."""

import subprocess
from collections.abc import Callable
from uuid import UUID

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from mizan import jobs, pdf, worker
from mizan.config import REPO_ROOT
from mizan.db import scope_to_org
from mizan.ingest import has_usable_text
from mizan.logging import configure_logging
from mizan.models import Document, DocumentPage
from mizan.pdf import UnreadablePdf
from mizan.storage import blobs
from tests.conftest import TEST_ORG
from tests.pdfs import INVOICE_TEXT, huge_page_pdf, locked_pdf, make_pdf
from tests.test_document_jobs import job_of, state

# ---- Opening a PDF ----


def code_of(action: Callable[[], object]) -> str:
    with pytest.raises(UnreadablePdf) as error:
        action()
    return error.value.code


def test_page_count() -> None:
    assert pdf.count_pages(make_pdf()) == 1
    assert pdf.count_pages(make_pdf([INVOICE_TEXT] * pdf.MAX_PAGES)) == pdf.MAX_PAGES


def test_too_many_pages() -> None:
    too_long = make_pdf([INVOICE_TEXT] * (pdf.MAX_PAGES + 1))
    assert code_of(lambda: pdf.count_pages(too_long)) == "too_many_pages"


def test_password_protected() -> None:
    assert code_of(lambda: pdf.count_pages(locked_pdf("secret"))) == "password_protected"
    assert pdf.count_pages(locked_pdf()) == 1  # opens without a password


@pytest.mark.parametrize("kept", [0.02, 0.3, 0.6, 0.9, 0.98])
def test_a_file_that_was_cut_off_is_damaged(kept: float) -> None:
    """PyMuPDF "repairs" most of these and opens them, with part of the content missing."""
    whole = make_pdf([INVOICE_TEXT] * 5)
    cut = whole[: int(len(whole) * kept)]
    assert code_of(lambda: pdf.count_pages(cut)) == "damaged_file"


def test_harmless_faults_are_accepted() -> None:
    whole = make_pdf()
    assert pdf.count_pages(whole + b"\r\n" * 3000) == 1  # blank space after the end
    start = whole.rindex(b"startxref")
    wrong_offset = whole[:start] + b"startxref\n7\n%%EOF\n"  # common in real files
    assert pdf.count_pages(wrong_offset) == 1


def test_a_reader_that_hangs_or_dies_means_a_damaged_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def hangs(*args: object, **kwargs: object) -> None:
        raise subprocess.TimeoutExpired("python", 1)

    monkeypatch.setattr(subprocess, "run", hangs)
    assert code_of(lambda: pdf.count_pages(make_pdf())) == "damaged_file"

    def killed(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess("python", -11, b"")

    monkeypatch.setattr(subprocess, "run", killed)
    assert code_of(lambda: pdf.count_pages(make_pdf())) == "damaged_file"


def test_our_own_fault_is_not_blamed_on_the_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def cannot_start(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess("python", 1, b"")

    monkeypatch.setattr(subprocess, "run", cannot_start)
    with pytest.raises(RuntimeError):
        pdf.count_pages(make_pdf())


def test_the_reader_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", "s3cr3t")
    seen = {}
    real = subprocess.run

    def spy(*args: object, **kwargs: object) -> object:
        seen.update(kwargs)
        return real(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", spy)
    pdf.count_pages(make_pdf())
    assert "s3cr3t" not in str(seen["env"])


def image_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20]), int.from_bytes(png[20:24])


def test_page_image_is_150_dpi_unless_the_page_is_enormous() -> None:
    width, height = image_size(pdf.page_image(make_pdf(), 1))
    assert (width, height) in {(1240, 1754), (1240, 1755)}  # A4, rounded
    width, height = image_size(pdf.page_image(huge_page_pdf(), 1))
    assert width * height <= pdf.MAX_PIXELS


def test_a_table_row_stays_on_one_line() -> None:
    assert REPO_ROOT is not None
    invoice = REPO_ROOT / "eval" / "datasets" / "ap_cases" / "D04" / "invoice.pdf"
    [page] = pdf.page_texts(invoice.read_bytes())
    row = next(line for line in page.splitlines() if "BR-6205-2RS" in line)
    cells = row.split()
    assert cells[-6:] == ["84821010", "120", "NOS", "245.00", "18%", "29,400.00"]


@pytest.mark.parametrize(
    ("pages", "usable"),
    [
        ([INVOICE_TEXT], True),
        (["", INVOICE_TEXT], True),  # a blank or scanned page beside a digital one
        ([], False),
        (["", " \n "], False),
        (["Scanned with CamScanner"] * 5, False),  # a scanner app's stamp is not the document
        (["\ufffd\ue001 " * 200], False),  # a font that can't be turned into letters
    ],
)
def test_usable_text(pages: list[str], usable: bool) -> None:
    assert has_usable_text(pages) is usable


# ---- The job ----


def add_upload(engine: Engine, data: bytes, pages: int = 1) -> UUID:
    with Session(engine) as db, db.begin():
        scope_to_org(db, TEST_ORG)
        document = Document(
            doc_type="invoice", sha256="0" * 64, file_name="x.pdf", byte_size=1, page_count=pages
        )
        db.add(document)
        db.flush()
        blobs.put(db, document.id, data)
        payload = {"document_id": str(document.id)}
        jobs.enqueue(db, "ingest", payload, org_id=TEST_ORG, key=f"ingest:{document.id}")
        return document.id


def run_worker(engine: Engine) -> None:
    while worker.run_once(engine, worker.JOB_TYPES):
        pass


def saved_pages(engine: Engine) -> list[DocumentPage]:
    with Session(engine) as db:
        scope_to_org(db, TEST_ORG)
        return list(db.scalars(select(DocumentPage).order_by(DocumentPage.page_no)))


def test_ingest_saves_the_text_and_image_of_each_page(queue: Engine) -> None:
    document = add_upload(queue, make_pdf([INVOICE_TEXT, "Page two"]), pages=2)
    run_worker(queue)
    assert job_of(queue, document).status == "done"
    first, second = saved_pages(queue)
    assert (first.page_no, second.page_no) == (1, 2)
    assert "INV-1" in first.text
    assert second.text.strip() == "Page two"
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        images = db.scalars(select(DocumentPage.image)).all()
    assert all(image.startswith(b"\x89PNG") for image in images)
    assert len(set(images)) == 2


def test_a_pdf_without_text_fails_as_no_text_layer(queue: Engine) -> None:
    document = add_upload(queue, make_pdf([""]))
    run_worker(queue)
    assert state(queue, document) == ("failed", "no_text_layer")
    assert job_of(queue, document).attempts == 1  # trying again wouldn't help


def test_ingest_can_run_twice(queue: Engine) -> None:
    document = add_upload(queue, make_pdf())
    run_worker(queue)
    before = [page.id for page in saved_pages(queue)]
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'queued'"))
    run_worker(queue)
    assert job_of(queue, document).status == "done"
    assert [page.id for page in saved_pages(queue)] == before


def test_no_transaction_is_open_while_the_pdf_is_read(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    open_transactions = []

    def spy(name: str) -> None:
        real = getattr(pdf, name)

        def wrapped(*args: object) -> object:
            with queue.connect() as conn:
                open_transactions.append(
                    conn.scalar(
                        text(
                            "SELECT count(*) FROM pg_stat_activity WHERE usename = 'mizan_app'"
                            " AND state = 'idle in transaction' AND datname = current_database()"
                        )
                    )
                )
            return real(*args)

        monkeypatch.setattr(pdf, name, wrapped)

    spy("page_texts")
    spy("page_image")
    add_upload(queue, make_pdf())
    run_worker(queue)
    assert open_transactions == [0, 0]


def test_the_document_is_processing_while_the_job_runs(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []
    document = add_upload(queue, make_pdf())
    real = pdf.page_texts

    def spy(data: bytes) -> list[str]:
        seen.append(state(queue, document))
        return real(data)

    monkeypatch.setattr(pdf, "page_texts", spy)
    assert state(queue, document) == ("uploaded", None)
    run_worker(queue)
    assert seen == [("processing", None)]


def test_document_text_is_never_logged(queue: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")
    add_upload(queue, make_pdf())
    run_worker(queue)
    captured = capsys.readouterr()
    assert "job_done" in captured.out
    assert "Example Traders" not in captured.out + captured.err
