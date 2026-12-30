"""The practice scans S01 to S08: made from D01-D20, scored apart from digital documents."""

import hashlib
import json
from pathlib import Path

import pytest
from eval import __main__ as command
from eval import extraction
from eval.score import score_document
from generators.scans import PRACTICE_SCANS, build_scans

from mizan import pdf, pictures
from mizan.ai import Ai
from mizan.extraction.answer import parse_answer
from mizan.extraction.check import check
from mizan.extraction.evidence import Page
from mizan.llm import ReplayProvider
from tests.gold import CASES, gold, page_texts, perfect_answer
from tests.pdfs import fitz, marked_as_turned

SCANS = extraction.SCANS
MODEL = "gemini-3.5-flash-lite"


def test_they_are_listed_with_their_hash_and_the_originals_answers() -> None:
    cases = extraction.cases_of("practice-scans")
    assert [case["id"] for case in cases] == [scan.id for scan in PRACTICE_SCANS]
    assert len(cases) == 8
    for case in cases:
        document, truth = (SCANS / case["id"] / file["name"] for file in case["files"])
        for path, file in zip((document, truth), case["files"], strict=True):
            assert hashlib.sha256(path.read_bytes()).hexdigest() == file["sha256"]
        original = CASES / f"{case['made_from']}.gold.json"
        assert truth.read_bytes() == original.read_bytes()
        assert not any(page.get_text().strip() for page in fitz.open(document))


def test_the_same_seed_gives_the_same_scans(tmp_path: Path) -> None:
    """Compares what is seen: the bytes of a JPEG may differ between systems."""
    build_scans(tmp_path)
    for new in tmp_path.glob("S*/*[fg]"):
        old = SCANS / new.relative_to(tmp_path)
        for page, before in zip(fitz.open(new), fitz.open(old), strict=True):
            ours, theirs = (p.get_pixmap(dpi=40).samples for p in (page, before))
            assert len(ours) == len(theirs)
            assert sum(abs(a - b) for a, b in zip(ours, theirs, strict=True)) / len(ours) < 1


def test_the_photo_is_saved_lying_down() -> None:
    photo = SCANS / "S07" / "invoice.jpg"
    size = pictures.size(photo.read_bytes())
    shown = fitz.open(photo)[0].rect
    assert size is not None and size[0] > size[1] and shown.width < shown.height


def test_the_practice_scans_are_no_part_of_another_split() -> None:
    for split in ("dev", "eval", *extraction.PRACTICE_SPLITS):
        assert not any(case["id"].startswith("S") for case in extraction.cases_of(split))
    uploads = list(extraction.uploads_of(extraction.cases_of("practice-scans")))
    assert len(uploads) == 8 and uploads[6].where == "S07/invoice"


@pytest.mark.parametrize(("field", "critical"), [("grand_total", 1), ("vendor_name", 0)])
def test_wrong_critical_values_marked_verified_are_counted_apart(field: str, critical: int) -> None:
    name = "D04/invoice"
    answer = perfect_answer(name)
    # Both are printed on the page, but as something else.
    answer[field] |= {"raw_text": "₹48,150.00", "evidence": "₹48,150.00"}
    page = page_texts(name)[0]
    reading = check(
        parse_answer(json.dumps(answer), "invoice"), [Page(page.text, page.words)], "invoice"
    )
    flags = score_document(name, reading, gold(name)).flagged
    assert (flags["verified_but_wrong"], flags["critical_verified_but_wrong"]) == (1, critical)


def test_no_wrong_critical_value_was_marked_verified() -> None:
    """The answers stored on 28 Dec, checked again with today's rules. OCR can differ a little
    between systems, so the other numbers are only in the report."""
    uploads = extraction.uploads_of(extraction.cases_of("practice-scans"))
    ai = Ai(provider=ReplayProvider(command.ANSWERS / "practice-scans"), model=MODEL)
    result = extraction.run(uploads, ai, max_cost=Ai().daily_budget)
    assert result.stopped is None and len(result.documents) == 8
    assert result.score.flagged["critical_verified_but_wrong"] == 0
    assert result.score.flagged["verified_in_extra_rows"] == 0
    status = {document.where: document.status for document in result.documents}
    assert status["S06/invoice"] == "needs_review"  # turned by 90 degrees


@pytest.mark.parametrize("more", [0, 90, 180])
def test_a_page_that_lies_on_either_side_or_on_its_head_is_read(more: int) -> None:
    """S06 must be turned by 90 degrees; with a note to show it turned further, by 180 or 270. The
    picture that the AI gets is then the same, so its stored answer fits."""
    [upload] = [
        upload for upload in extraction.uploads_of(extraction.cases_of("practice-scans"))
        if upload.case == "S06"
    ]  # fmt: skip
    data = marked_as_turned((SCANS / "S06" / "invoice.pdf").read_bytes(), -more)

    def pages_of(_: extraction.Upload) -> list[tuple[pdf.PageText, bytes]]:
        page = pdf.read_scan(data, 1)
        assert page is not None and page.turned == 90 + more
        return [(page, pdf.page_image(data, 1, "jpeg", page.turned))]

    ai = Ai(provider=ReplayProvider(command.ANSWERS / "practice-scans"), model=MODEL)
    result = extraction.run([upload], ai, max_cost=Ai().daily_budget, pages_of=pages_of)
    assert result.stopped is None and result.documents[0].status == "needs_review"
    score = result.score
    assert score.flagged["verified_but_wrong"] == score.flagged["verified_in_extra_rows"] == 0
    assert score.total("wrong") == score.total("invented") == 0
    assert score.rows["missed"] == score.rows["extra"] == 0
    assert score.total("right") - score.flagged["flagged_but_right"] >= 20  # read without a check
