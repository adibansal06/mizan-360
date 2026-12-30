"""Pages without text of their own: read by OCR, and never trusted more than that.

The AI gets only the picture of such a page, so its answer and the OCR text are two independent
readings (ADR-005).
"""

import json
import subprocess
from datetime import timedelta
from functools import lru_cache
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from mizan import ingest, jobs, pdf, worker
from mizan.ai import Ai
from mizan.db import scope_to_org
from mizan.extraction.answer import parse_answer
from mizan.extraction.check import check
from mizan.extraction.evidence import Page
from mizan.extraction.read import SCAN_WORDS, first_request, page_input
from mizan.jobs import JobLost
from mizan.llm import Image, LLMRequest, Text, worst_cost
from mizan.models import DocumentPage, ExtractedField, Invoice, LlmCall
from mizan.pdf import OcrFailed, PageText, reads_like_a_document
from mizan.records import scanned_pages, turned_pages, unreadable_pages
from mizan.storage import blobs
from tests.ai import MODEL, answered, make_ai, perfect
from tests.conftest import TEST_ORG
from tests.gold import page_texts, pdf_bytes, perfect_answer
from tests.pdfs import blurred, fitz, joined, make_pdf, photo, scanned
from tests.test_document_jobs import job_of, state
from tests.test_ingest import add_upload, image_size, saved_pages
from tests.test_jobs import get_errors
from tests.test_reading import rows, work

D04 = "D04/invoice"
REAL_RUN = subprocess.run


@lru_cache
def scan(name: str = D04, turned: int = 0) -> bytes:
    return scanned(pdf_bytes(name), turned=turned)


@lru_cache
def unclear() -> bytes:
    return blurred(pdf_bytes(D04))


@lru_cache
def ocr_text() -> PageText:
    page = pdf.read_scan(scan(), 1)
    assert page is not None
    return page


def assert_same_places(page: PageText) -> None:
    """D04's number at the top of the page. It is printed at the foot too, in small letters."""
    found, printed = (
        min((word[1], *word[:4]) for word in words if word[4] == "UB-7724")
        for words in (page.words, page_texts(D04)[0].words)
    )
    assert found == pytest.approx(printed, abs=0.01)


@lru_cache
def picture() -> bytes:
    return pdf.page_image(scan(), 1, "jpeg")


def sent_text(request: LLMRequest) -> str:
    return " ".join(part.text for part in request.content if isinstance(part, Text))


# ---- OCR ----


def test_a_clean_scan_is_read_with_the_positions_of_its_words() -> None:
    page = ocr_text()
    assert page.source == "ocr"
    assert "Udaharan Bearings" in page.text
    assert_same_places(page)


def test_a_scan_with_a_rotation_mark_is_read_as_it_is_shown() -> None:
    """Scanners often store the picture sideways, with a note to turn it."""
    document = fitz.open(stream=scan(turned=-90))
    document[0].set_rotation(90)
    page = pdf.read_scan(document.tobytes(), 1)
    assert page is not None
    assert_same_places(page)


@pytest.fixture
def tries(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How often each page was put through OCR."""
    counts: list[int] = []

    def run(command: list[str], **kwargs: Any) -> Any:
        done = REAL_RUN(command, **kwargs)
        if "ocr" in command:
            counts.append(len(done.stdout.splitlines()))
        return done

    monkeypatch.setattr(subprocess, "run", run)
    return counts


@pytest.mark.parametrize("turned", [90, 180, 270])
def test_a_turned_page_is_turned_back_with_its_picture_and_its_words(turned: int) -> None:
    data = scan(turned=turned)
    page = pdf.read_scan(data, 1)
    assert page is not None
    assert page.turned == 360 - turned
    assert "Udaharan Bearings" in page.text
    assert_same_places(page)
    [upright] = fitz.open(stream=pdf.page_image(data, 1, "png", page.turned))
    [expected] = fitz.open(stream=pdf.page_image(scan(), 1, "png"))
    seen, wanted = (each.get_pixmap(dpi=30, colorspace="gray") for each in (upright, expected))
    assert (seen.width, seen.height) == (wanted.width, wanted.height)
    apart = sum(abs(a - b) for a, b in zip(seen.samples, wanted.samples, strict=True))
    assert apart / len(seen.samples) < 3  # of 255


def test_a_photo_without_a_note_is_turned_too() -> None:
    lying = photo(scan(turned=90))
    page = pdf.read_scan(lying, 1)
    assert page is not None and page.turned == 270
    assert_same_places(page)
    width, height = image_size(pdf.page_image(lying, 1, "png", page.turned))
    assert height > width


def test_a_straight_page_is_put_through_ocr_only_once(tries: list[int]) -> None:
    page = pdf.read_scan(scan(), 1)
    assert page is not None and page.turned == 0
    assert tries == [1]


def test_an_unclear_page_is_still_refused_after_every_turn(tries: list[int]) -> None:
    assert pdf.read_scan(unclear(), 1) is None
    assert tries == [4]


def stops_after(monkeypatch: pytest.MonkeyPatch, said: bytes, code: int | None) -> None:
    def run(command: list[str], **kwargs: Any) -> Any:
        if code is None:
            raise subprocess.TimeoutExpired(command, kwargs["timeout"], output=said)
        return subprocess.CompletedProcess(command, code, said)

    monkeypatch.setattr(subprocess, "run", run)


@pytest.mark.parametrize("code", [None, 3, -9])
def test_what_was_seen_counts_when_the_turns_run_out_of_time_or_memory(
    monkeypatch: pytest.MonkeyPatch, code: int | None
) -> None:
    """Otherwise an unclear page, refused as such before, would now fail as "took too long"."""
    noise = json.dumps({"result": {"text": "x7 " * 100, "words": [], "turned": 0}}).encode()
    good = {"text": page_texts(D04)[0].text, "words": [], "turned": 90}
    read = json.dumps({"result": good}).encode()
    stops_after(monkeypatch, noise + b"\n" + read[:50], code)
    assert pdf.read_scan(b"", 1) is None
    stops_after(monkeypatch, noise + b"\n" + read + b"\n" + read[:50], code)
    page = pdf.read_scan(b"", 1)
    assert page is not None and page.turned == 90


def test_letters_alone_are_not_text() -> None:
    noise = "raa poner58% N Be qASS 7 22m CcoS 2Y QOD43a esao asc ek sor Rome " * 20
    assert pdf.has_usable_text([noise]) and not reads_like_a_document(noise)


@pytest.mark.parametrize("name", ["D01/grn-1", "D02/invoice", "D02/po", "H03/grn-1", D04])
def test_real_documents_read_like_documents(name: str) -> None:
    assert all(reads_like_a_document(page.text) for page in page_texts(name))


# ---- Two independent readings ----


def misread() -> Page:
    """What OCR made of D04's picture in the owner's trial: the rupee sign became a 7."""
    page = page_texts(D04)[0]
    words = [(*word[:4], word[4].replace("₹48,150.00", "748,150.00")) for word in page.words]
    return Page(page.text.replace("₹48,150.00", "748,150.00"), words)


def test_a_value_that_ocr_read_differently_is_flagged_and_kept_as_the_ai_read_it() -> None:
    answer = perfect_answer(D04)
    answer["subtotal"] |= {"raw_text": "48,150.00", "evidence": "48,150.00"}
    reading = check(parse_answer(answered(answer).text, "invoice"), [misread()], "invoice")
    subtotal = reading.header["subtotal"]
    assert (subtotal.raw_text, subtotal.value) == ("48,150.00", "48150.00")
    assert (subtotal.confidence, subtotal.problem) == ("plausible", "evidence_not_found")
    assert subtotal.needs_check and reading.needs_review


def test_an_o_is_never_taken_for_a_zero() -> None:
    page = page_texts(D04)[0]
    raw = perfect_answer(D04)["vendor_gstin"]["raw_text"]
    assert "0" in raw
    words = [(*w[:4], w[4].replace(raw, raw.replace("0", "O"))) for w in page.words]
    wrong = Page(page.text.replace(raw, raw.replace("0", "O")), words)
    reading = check(parse_answer(perfect(D04).text, "invoice"), [wrong], "invoice")
    gstin = reading.header["vendor_gstin"]
    assert gstin.raw_text == raw and gstin.confidence != "verified" and gstin.needs_check


def test_the_ai_gets_no_text_of_a_scanned_page_but_the_text_of_a_digital_one(
    queue: Engine,
) -> None:
    add_upload(queue, joined(pdf_bytes("D04/po"), scan()), pages=2)
    ai, provider = make_ai(perfect(D04))
    work(queue, ai)
    [request] = provider.requests
    sent = sent_text(request)
    assert "NIS-PO-2318" in sent and "Ludhiana" in sent  # page 1, from the file
    assert "UB-7724" not in sent and "Udaharan Bearings Pvt. Ltd. UB" not in sent
    assert sum(isinstance(part, Image) for part in request.content) == 2
    assert "Page 2 is a scan" in sent and "Page 1 is a scan" not in sent


def test_a_digital_document_is_asked_about_exactly_as_before() -> None:
    """Otherwise the stored answers of the evals would no longer fit."""
    page = page_texts(D04)[0]
    request = first_request(Ai(model=MODEL), "invoice", [page_input(page, b"\x89PNG")])
    kinds = [type(part) for part in request.content]
    assert kinds == [Text, Image, Text, Text]
    third = request.content[2]
    assert isinstance(third, Text) and third.text.startswith('<page number="1">\n')


def test_a_scan_has_room_for_its_answer_and_fits_the_budget() -> None:
    model = "gemini-3.5-flash-lite"
    page = PageText("", [], source="ocr")
    for count in (1, pdf.MAX_PAGES):
        pages = [page_input(page, picture())] * count
        request = first_request(Ai(model=model), "invoice", pages)
        assert request.max_tokens >= 34 * 240 + 1700  # D02's longest page of rows
        assert worst_cost(request) <= Ai().document_budget
    assert SCAN_WORDS >= 34 * 14


# ---- The job ----


def test_a_scan_is_read_and_its_source_is_saved(queue: Engine) -> None:
    document = add_upload(queue, scan())
    work(queue, make_ai(perfect(D04))[0])
    [page] = saved_pages(queue)
    assert page.text_source == "ocr" and "UB-7724" in page.text
    status, reason = state(queue, document)
    assert (status, reason) == ("needs_review", None)  # its rupee signs aren't in the OCR text
    fields = {row.name: row for row in rows(queue, ExtractedField)}
    assert fields["document_number"].confidence == "verified"
    assert fields["grand_total"].needs_check
    assert rows(queue, Invoice)[0].document_number == "UB-7724"


def test_a_mixed_pdf_keeps_its_digital_page_as_it_is(queue: Engine) -> None:
    document = add_upload(queue, joined(pdf_bytes("D04/po"), scan()), pages=2)
    work(queue, make_ai(perfect(D04))[0])
    first, second = saved_pages(queue)
    assert (first.text_source, second.text_source) == ("file", "ocr")
    [digital] = page_texts("D04/po")
    assert first.text == digital.text
    assert [tuple(word) for word in first.words] == digital.words
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        assert scanned_pages(db, document) == [2] and unreadable_pages(db, document) == []


def test_a_turned_page_is_saved_upright_beside_one_that_was_not(queue: Engine) -> None:
    data = joined(scan(), scan(turned=90))
    document = add_upload(queue, data, pages=2)
    ai, provider = make_ai(perfect(D04))
    work(queue, ai)
    first, second = saved_pages(queue)
    assert (first.turned, second.turned) == (0, 270)
    assert "UB-7724" in second.text
    [request] = provider.requests
    sent = [part.data for part in request.content if isinstance(part, Image)]
    assert sent == [pdf.page_image(data, 1, "jpeg"), pdf.page_image(data, 2, "jpeg", 270)]
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        assert sent == list(db.scalars(select(DocumentPage.image).order_by(DocumentPage.page_no)))
        assert blobs.get(db, document) == data  # the file itself never changes
        assert [(page.page_no, page.turned) for page in turned_pages(db, document)] == [(2, 270)]
        assert unreadable_pages(db, document) == []


def test_no_readable_page_means_failed_and_the_ai_is_not_asked(queue: Engine) -> None:
    document = add_upload(queue, unclear())
    ai, provider = make_ai()
    work(queue, ai)
    assert state(queue, document) == ("failed", "unreadable_scan")
    assert provider.requests == [] and rows(queue, LlmCall) == []
    assert job_of(queue, document).attempts == 1
    [page] = saved_pages(queue)
    assert page.text.strip() == ""  # what OCR made of it is worth nothing, so it isn't kept


def test_one_unreadable_page_means_review(queue: Engine) -> None:
    document = add_upload(queue, joined(pdf_bytes(D04), unclear()), pages=2)
    work(queue, make_ai(perfect(D04))[0])
    assert state(queue, document) == ("needs_review", None)
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        assert unreadable_pages(db, document) == [2]


def test_a_value_on_an_unreadable_page_is_never_verified() -> None:
    reading = check(
        parse_answer(perfect(D04).text, "invoice"), [Page("", [], readable=False)], "invoice"
    )
    read = [field for field in reading.header.values() if field.raw_text]
    assert read and all(field.confidence != "verified" for field in read)


def ocr_ends_with(monkeypatch: pytest.MonkeyPatch, outcome: Exception | int) -> None:
    def run(command: list[str], **kwargs: Any) -> Any:
        if "ocr" not in command:
            return REAL_RUN(command, **kwargs)
        if isinstance(outcome, Exception):
            raise outcome
        return subprocess.CompletedProcess(command, outcome, b"")

    monkeypatch.setattr(subprocess, "run", run)


@pytest.mark.parametrize("outcome", [subprocess.TimeoutExpired("python", 30), -11, 3])
def test_ocr_that_hangs_or_crashes_fails_the_document_and_not_the_worker(
    queue: Engine, monkeypatch: pytest.MonkeyPatch, outcome: Exception | int
) -> None:
    with monkeypatch.context() as broken:
        ocr_ends_with(broken, outcome)
        with pytest.raises(OcrFailed):
            pdf.read_scan(scan(), 1)
        document = add_upload(queue, scan())
        work(queue, make_ai()[0])
        assert state(queue, document) == ("failed", "scan_failed")
    assert get_errors(queue) == []  # expected, so not a fault of ours
    assert saved_pages(queue) == []  # so that Retry reads it again
    retry(queue, document)
    work(queue, make_ai(perfect(D04))[0])
    assert state(queue, document)[0] == "needs_review"


def retry(engine: Engine, document: UUID) -> None:
    with Session(engine) as db, db.begin():
        scope_to_org(db, TEST_ORG)
        assert jobs.retry(db, org_id=TEST_ORG, key=f"ingest:{document}")


def test_a_scan_that_failed_before_ocr_existed_can_be_retried(queue: Engine) -> None:
    document = add_upload(queue, scan())
    with queue.begin() as conn:  # as the old version left it: failed, and no page saved
        conn.execute(text("UPDATE jobs SET status = 'failed', attempts = 1"))
    with Session(queue) as db, db.begin():
        scope_to_org(db, TEST_ORG)
        db.execute(text("UPDATE documents SET status='failed', failure_reason='no_text_layer'"))
    retry(queue, document)
    work(queue, make_ai(perfect(D04))[0])
    assert state(queue, document) == ("needs_review", None)


# ---- A long scan ----


def fake_ocr(monkeypatch: pytest.MonkeyPatch, before_page: Any = lambda page_no: None) -> None:
    def read_scan(data: bytes, page_no: int) -> PageText:
        before_page(page_no)
        return ocr_text()

    monkeypatch.setattr(pdf, "read_scan", read_scan)
    monkeypatch.setattr(pdf, "page_image", lambda *args: picture())


def test_twenty_slow_pages_never_leave_the_job_free_for_another_worker(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each page takes 40 s of a 10-minute lease, so 20 pages take longer than the lease."""
    left: list[float] = []

    def slow(page_no: int) -> None:
        with queue.begin() as conn:
            left.append(
                conn.execute(
                    text("SELECT extract(epoch FROM locked_until - now()) FROM jobs")
                ).scalar_one()
            )
            conn.execute(text("UPDATE jobs SET locked_until = locked_until - interval '40 s'"))
        assert jobs.claim(queue, {}) is None

    fake_ocr(monkeypatch, slow)
    document = add_upload(queue, make_pdf([""] * 20), pages=20)
    work(queue, make_ai(perfect(D04))[0])
    assert state(queue, document)[0] == "needs_review"
    assert len(saved_pages(queue)) == len(left) == 20
    lease = worker.job_types(Ai())["ingest"].lease
    assert min(left) > lease.total_seconds() - 5  # renewed before every page
    longest = pdf.OPEN_SECONDS + pdf.OCR_SECONDS + pdf.RENDER_SECONDS + 2 * 65
    assert lease > timedelta(seconds=2 * longest)


def test_a_worker_that_lost_the_job_stops_before_the_next_page(
    queue: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def taken(page_no: int) -> None:
        if page_no == 3:
            with queue.begin() as conn:
                conn.execute(text("UPDATE jobs SET attempts = attempts + 1"))

    fake_ocr(monkeypatch, taken)
    add_upload(queue, make_pdf([""] * 5), pages=5)
    ai, provider = make_ai()
    work(queue, ai)
    assert len(saved_pages(queue)) == 3 and provider.requests == []


def test_saved_pages_are_not_read_again(queue: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def dies_once(page_no: int) -> None:
        seen.append(page_no)
        if seen == [1, 2, 3]:
            raise OcrFailed

    fake_ocr(monkeypatch, dies_once)
    document = add_upload(queue, make_pdf([""] * 4), pages=4)
    work(queue, make_ai()[0])
    assert state(queue, document) == ("failed", "scan_failed")
    retry(queue, document)
    work(queue, make_ai(perfect(D04))[0])
    assert seen == [1, 2, 3, 3, 4]


def test_renewing_a_job_that_is_no_longer_ours_is_refused(queue: Engine) -> None:
    add_upload(queue, make_pdf())
    job = jobs.claim(queue, {})
    assert job is not None
    with queue.begin() as conn:
        conn.execute(text("UPDATE jobs SET attempts = attempts + 1"))
    with Session(queue) as db:
        scope_to_org(db, TEST_ORG)
        with pytest.raises(JobLost):
            jobs.renew(db, job, ingest.LEASE)


def test_a_page_must_say_where_its_text_comes_from(queue: Engine) -> None:
    assert DocumentPage.__table__.c.text_source.server_default is None
    assert not DocumentPage.__table__.c.text_source.nullable
