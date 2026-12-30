"""Reading PDFs, and the ingest job that saves each page's text and image."""

import io
import json
import subprocess
import sys
from collections.abc import Callable
from uuid import UUID

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from mizan import jobs, pdf, worker
from mizan.ai import Ai
from mizan.config import REPO_ROOT
from mizan.db import scope_to_org
from mizan.logging import configure_logging
from mizan.models import Document, DocumentPage
from mizan.pdf import PageText, UnreadablePdf, has_usable_text
from mizan.storage import blobs
from tests.conftest import TEST_ORG
from tests.pdfs import (
    INVOICE_TEXT,
    fitz,
    huge_page_pdf,
    locked_pdf,
    make_pdf,
    unpacks_to_something_huge,
)
from tests.test_dataset import fields_of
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
    [page] = pdf.read_pages(invoice.read_bytes())
    row = next(line for line in page.text.splitlines() if "BR-6205-2RS" in line)
    cells = row.split()
    assert cells[-6:] == ["84821010", "120", "NOS", "245.00", "18%", "29,400.00"]


@pytest.mark.parametrize("folder", [f"D{n:02}" for n in range(1, 21)])
def test_every_printed_value_is_found_in_the_words_of_its_page(folder: str) -> None:
    """The sorted text can't do this: when a cell wraps, its neighbours land in the middle."""
    assert REPO_ROOT is not None
    for gold in sorted((REPO_ROOT / "eval/datasets/ap_cases" / folder).glob("*.gold.json")):
        file = gold.with_name(gold.name.replace(".gold.json", ".pdf"))
        pages = [" ".join(w[4] for w in p.words) for p in pdf.read_pages(file.read_bytes())]
        for field in fields_of(json.loads(gold.read_text("utf-8"))):
            if field["raw_text"] is not None:
                printed = " ".join(field["raw_text"].split())
                assert printed in pages[field["page"] - 1], (gold.name, printed)


@pytest.mark.parametrize("rotation", [0, 90])
def test_words_have_positions_as_the_page_is_shown(rotation: int) -> None:
    """Parts of the page's width and height, so they fit the picture at any size."""
    document = fitz.open(stream=make_pdf(), filetype="pdf")
    document[0].set_rotation(rotation)
    [page] = pdf.read_pages(document.tobytes())
    x0, y0, x1, y1, word = page.words[0]
    assert word == "Tax"
    assert 0 < x0 < x1 < 1 and 0 < y0 < y1 < 1
    left, baseline = 72 / 595, 400 / 842  # where make_pdf() puts the text
    if rotation == 0:
        assert x0 == pytest.approx(left, abs=0.002) and y0 < baseline < y1
    else:  # turned clockwise: the old bottom is now on the left
        assert y0 == pytest.approx(left, abs=0.002) and x0 < 1 - baseline < x1


def test_a_small_file_that_unpacks_to_something_huge_is_refused() -> None:
    if sys.platform == "win32":
        pytest.skip("Windows has no such limit; the server, which runs Linux, does")
    huge = unpacks_to_something_huge()
    assert len(huge) < 1024**2
    assert code_of(lambda: pdf.count_pages(huge)) == "damaged_file"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such limit")
@pytest.mark.parametrize(("megabytes", "fits"), [(300, True), (512, False)])
def test_the_pdf_process_gets_at_most_512_mb(megabytes: int, fits: bool) -> None:
    """Tries it. The peak that Linux reports for a child includes the size of its parent."""
    code = f"from mizan import pdf; pdf._limit_memory(); bytearray({megabytes} * 1024**2)"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)  # noqa: S603
    assert (done.returncode == 0) is fits
    assert fits or "MemoryError" in done.stderr


def test_running_out_of_memory_is_the_files_fault(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_memory(*args: object) -> None:
        raise MemoryError

    monkeypatch.setattr(pdf, "_answers", no_memory)
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"")))
    monkeypatch.setattr(sys, "argv", ["mizan.pdf", "count"])
    monkeypatch.setattr(pdf, "_limit_memory", lambda: None)
    with pytest.raises(SystemExit) as stopped:
        pdf._main()
    assert stopped.value.code not in (0, 1)  # 1 would mean a fault of ours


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
    """Without an API key: the pages are saved, then the document fails."""
    while worker.run_once(engine, worker.job_types(Ai())):
        pass


def saved_pages(engine: Engine) -> list[DocumentPage]:
    with Session(engine) as db:
        scope_to_org(db, TEST_ORG)
        return list(db.scalars(select(DocumentPage).order_by(DocumentPage.page_no)))


def test_ingest_saves_the_text_and_image_of_each_page(queue: Engine) -> None:
    document = add_upload(queue, make_pdf([INVOICE_TEXT, "Page two"]), pages=2)
    run_worker(queue)
    assert state(queue, document) == ("failed", "ai_not_configured")
    first, second = saved_pages(queue)
    assert (first.page_no, second.page_no) == (1, 2)
    assert "INV-1" in first.text
    assert [word[4] for word in second.words] == ["Page", "two"]
    assert second.text.strip() == "Page two"
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        images = db.scalars(select(DocumentPage.image)).all()
    # The second page has too little text to be a digital page, so it is kept as a scan.
    assert sorted(image[:4] for image in images) == [b"\x89PNG", b"\xff\xd8\xff\xe0"]
    assert len(set(images)) == 2


def test_a_pdf_with_nothing_to_read_fails_as_unreadable(queue: Engine) -> None:
    document = add_upload(queue, make_pdf([""]))
    run_worker(queue)
    assert state(queue, document) == ("failed", "unreadable_scan")
    assert job_of(queue, document).attempts == 1  # trying again wouldn't help


def test_ingest_can_run_twice(queue: Engine) -> None:
    document = add_upload(queue, make_pdf())
    run_worker(queue)
    before = [page.id for page in saved_pages(queue)]
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET status = 'queued'"))
    run_worker(queue)
    assert state(queue, document) == ("failed", "ai_not_configured")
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

    spy("read_pages")
    spy("page_image")
    add_upload(queue, make_pdf())
    run_worker(queue)
    assert open_transactions == [0, 0]


def test_the_document_is_processing_while_the_job_runs(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = []
    document = add_upload(queue, make_pdf())
    real = pdf.read_pages

    def spy(data: bytes) -> list[PageText]:
        seen.append(state(queue, document))
        return real(data)

    monkeypatch.setattr(pdf, "read_pages", spy)
    assert state(queue, document) == ("uploaded", None)
    run_worker(queue)
    assert seen == [("processing", None)]


def test_document_text_is_never_logged(queue: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")
    add_upload(queue, make_pdf())
    run_worker(queue)
    captured = capsys.readouterr()
    assert "job_failed" in captured.out  # no API key
    assert "Example Traders" not in captured.out + captured.err
