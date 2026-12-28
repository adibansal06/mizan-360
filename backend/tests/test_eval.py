"""The extraction score: right answers score full marks, and planted mistakes are counted."""

import json
import re
import shutil
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from eval import __main__ as command
from eval import extraction
from eval.extraction import Upload, uploads_of

from mizan.ai import Ai
from mizan.extraction.read import PageInput, first_request
from mizan.llm import LLMRequest, ReplayProvider, worst_cost
from mizan.llm import RecordingProvider as Recording
from mizan.pdf import PageText
from tests.ai import MODEL, answered, down, make_ai, perfect
from tests.gold import gold, page_texts, perfect_answer

PNG = b"\x89PNG" + bytes(20)
D04 = extraction.cases_of("dev", ("D04", "D04"))


def pages_of(upload: Upload) -> list[tuple[PageText, bytes]]:
    return [(page, PNG) for page in page_texts(upload.where)]


def run(uploads: list[Upload], ai: Ai, max_cost: str = "1") -> extraction.Run:
    return extraction.run(
        uploads, ai, Decimal(max_cost), pages_of=pages_of, sleep=lambda seconds: None
    )


def test_perfect_answers_on_every_dev_document() -> None:
    cases = extraction.cases_of("dev")
    uploads = list(uploads_of(cases))
    assert len(uploads) == 56
    result = run(uploads, make_ai(*[perfect(upload.where) for upload in uploads])[0])
    found = extraction.report(result, Ai(model=MODEL), cases, "test")
    assert [found["values"][name] for name in ("wrong", "missed", "invented")] == [0, 0, 0]
    assert found["rows"]["found"] == found["rows"]["printed"] and found["rows"]["extra"] == 0
    assert found["flags"].get("flagged_but_right", 0) == 0
    assert found["types"] == {"right_type": 56, "wrongly_questioned": 0}
    assert found["statuses"] == {"extracted": 54, "needs_review": 2}
    assert found["cost_usd"] == str(56 * Decimal("0.001"))
    assert "field" in extraction.as_text(found)


def invoice() -> list[Upload]:
    return [upload for upload in uploads_of(D04) if upload.file == "invoice.pdf"]


def test_planted_mistakes_are_counted() -> None:
    answer: dict[str, Any] = perfect_answer("D04/invoice")
    answer["grand_total"] |= {"raw_text": "₹48,150.00", "evidence": "₹48,150.00"}  # the subtotal
    answer["discount"] |= {"raw_text": "5.00", "evidence": "5.00", "page": 1}  # not printed
    answer["due_date"] |= {"raw_text": "", "evidence": "", "null_reason": "not_present"}
    answer["lines"][1] = {**answer["lines"][1], **dict.fromkeys(answer["lines"][1], "x"),
                          "page": 1, "illegible": []}  # fmt: skip
    score = run(invoice(), make_ai(answered(answer))[0]).score
    assert score.fields["grand_total"]["wrong"] == 1
    assert score.fields["discount"]["invented"] == 1
    assert score.fields["due_date"]["missed"] == 1
    assert score.rows == {"printed": 2, "found": 1, "missed": 1, "extra": 1}
    assert score.flagged["verified_but_wrong"] == 1  # the total: evidence alone can't catch it
    assert not any("48,150" in failure for failure in score.failures)


def test_an_ambiguous_date_must_not_be_chosen() -> None:
    [upload] = [u for u in uploads_of(extraction.cases_of("dev", ("D07", "D07")))
                if u.file == "invoice.pdf"]  # fmt: skip
    score = run([upload], make_ai(perfect("D07/invoice"))[0]).score
    assert score.fields["document_date"]["right"] == 1


def test_a_file_uploaded_as_another_type_counts_only_if_that_is_noticed() -> None:
    case = {**D04[0], "extra_uploads": [{"document": "po.pdf", "uploaded_as": "invoice"}]}
    extra = list(uploads_of([case]))[-1]
    assert (extra.where, extra.doc_type, extra.right_type) == ("D04/po", "invoice", False)
    noticed = {**perfect_answer("D04/invoice"), "detected_type": "purchase_order"}
    result = run([extra, extra], make_ai(answered(noticed), perfect("D04/invoice"))[0])
    assert result.wrong_type == {"wrong_type": 2, "noticed": 1}
    assert result.score.fields == {}


def test_failures_and_the_limit_on_cost() -> None:
    uploads = invoice() * 2
    result = run(uploads, make_ai(*[down()] * 5, answered("{"), answered("{"))[0])
    assert [document.status for document in result.documents] == ["ai_unavailable", "schema"]
    result = run(uploads, make_ai()[0], max_cost="0.0001")
    assert result.stopped and result.documents == []
    result = run(uploads, make_ai(document_budget=Decimal(0))[0])
    assert {document.status for document in result.documents} == {"budget_exceeded"}


def test_a_daily_limit_stops_the_run_and_it_continues_without_asking_again(tmp_path: Any) -> None:
    uploads = list(uploads_of(D04))
    first, provider = make_ai(perfect(uploads[0].where), down("daily_limit"))
    stopped = run(uploads, replace(first, provider=Recording(provider, tmp_path)))
    assert stopped.stopped == f"daily_limit at {uploads[1].where}"
    assert len(stopped.documents) == 1

    second, provider = make_ai(*[perfect(upload.where) for upload in uploads[1:]])
    ai = replace(second, provider=Recording(provider, tmp_path))
    result = run(uploads, ai)
    assert result.stopped is None and len(result.documents) == len(uploads)
    assert len(provider.requests) == len(uploads) - 1
    found = extraction.report(result, ai, D04, "test")
    assert (found["calls"], found["new_calls"]) == (len(uploads), len(uploads) - 1)


def test_a_limit_that_does_not_pass_stops_the_run_too() -> None:
    waits: list[float] = []
    ai, provider = make_ai(*[down("rate_limited")] * 5)
    result = extraction.run(invoice() * 2, ai, Decimal(1), pages_of=pages_of, sleep=waits.append)
    assert result.stopped == "rate_limited at D04/invoice"
    assert waits == [60, 60, 60, 60]  # the limit is per minute
    assert len(provider.requests) == 5


def test_the_pause_comes_between_real_calls_only(tmp_path: Any) -> None:
    def waits(*steps: Any) -> list[float]:
        found: list[float] = []
        ai, provider = make_ai(*steps)
        extraction.run(
            invoice() * 2, replace(ai, provider=Recording(provider, tmp_path)), Decimal(1),
            pages_of=pages_of, sleep=found.append, pause=5,
        )  # fmt: skip
        return found

    answers = [down(), perfect("D04/invoice")]  # the second document is the same question
    first = waits(*answers)
    assert first[1] == pytest.approx(5, abs=0.5)  # after the queue's own wait
    assert waits() == []


def test_failures_say_which_wrong_values_were_marked_verified() -> None:
    answer: dict[str, Any] = perfect_answer("D04/invoice")
    answer["grand_total"] |= {"raw_text": "₹48,150.00", "evidence": "₹48,150.00"}
    score = run(invoice(), make_ai(answered(answer))[0]).score
    assert "D04/invoice grand_total: wrong, but VERIFIED" in score.failures


def test_the_scoring_half_reports_only_totals() -> None:
    cases = [{**D04[0], "split": "eval"}]
    ai, _ = make_ai(perfect("D04/invoice"))
    found = extraction.report(run(invoice(), ai), ai, cases, "v1")
    assert found["failures"] is None and found["per_document"] is None


def test_stored_answers_give_the_same_score(tmp_path: Any) -> None:
    ai, _ = make_ai(perfect("D04/invoice"))
    assert ai.provider is not None
    live = run(invoice(), replace(ai, provider=Recording(ai.provider, tmp_path)))
    replayed = run(invoice(), replace(ai, provider=ReplayProvider(tmp_path)))
    assert replayed.score == live.score
    assert replayed.documents[0].cost_usd == live.documents[0].cost_usd


def question(model: str, doc_type: str, texts: list[str]) -> LLMRequest:
    size = (1240).to_bytes(4) + (1754).to_bytes(4)
    png = b"\x89PNG\r\n\x1a\n" + bytes(4) + b"IHDR" + size + b"IEND"
    return first_request(Ai(model=model), doc_type, [PageInput(text, png) for text in texts])


@pytest.mark.parametrize(
    ("name", "model"),
    [
        ("D04/invoice", "claude-haiku-5-5"),
        ("D04/invoice", "claude-sonnet-5-6"),
        ("D04/invoice", "gemini-3.5-flash-lite"),
        ("D02/invoice", "claude-haiku-5-5"),
        ("D02/invoice", "gemini-3.5-flash-lite"),
        # Not D02 on Sonnet: its 34 rows no longer fit (ADR-006a).
    ],
)
def test_a_document_fits_its_budget(name: str, model: str) -> None:
    texts = [page.text for page in page_texts(name)]
    assert worst_cost(question(model, gold(name)["doc_type"], texts)) <= Ai().document_budget


def test_fifty_rows_have_room_and_two_tries_fit_the_budget() -> None:
    """D02's 34 rows were cut off. Gemini used 230 to 240 tokens for each."""
    first, second = (page.text.splitlines() for page in page_texts("D02/invoice"))
    is_row = re.compile(r" *\d+ .*%")
    rows = [line for line in first if is_row.match(line)]
    end = [line for line in second if not is_row.match(line)]
    second = rows[: 50 - len(rows)] + end
    assert sum(bool(is_row.match(line)) for line in first + second) == 50

    texts = ["\n".join(first), "\n".join(second)]
    request = question("gemini-3.5-flash-lite", "invoice", texts)
    header = 1700  # all of D04's answer, with its thinking and its two rows
    assert request.max_tokens >= 50 * 240 + header
    assert 2 * worst_cost(request) <= Ai().document_budget


def test_a_changed_answer_file_changes_the_gold_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shutil.copytree(extraction.CASES / "D04", tmp_path / "D04")
    monkeypatch.setattr(extraction, "CASES", tmp_path)
    before = extraction.gold_hash(D04)
    assert extraction.report(extraction.Run(), Ai(model=MODEL), D04, "t")["gold_hash"] == before

    pdf = tmp_path / "D04" / "po.pdf"
    pdf.write_bytes(pdf.read_bytes() + b" ")
    assert extraction.gold_hash(D04) == before  # the documents have dataset_hash

    answers = tmp_path / "D04" / "po.gold.json"
    answers.write_text(answers.read_text("utf-8").replace("Northline", "Southline"), "utf-8")
    assert extraction.gold_hash(D04) != before


def test_a_run_stops_before_it_goes_over_the_limit_on_calls(tmp_path: Any) -> None:
    uploads = list(uploads_of(D04))
    ai, provider = make_ai(down(), perfect(uploads[0].where), perfect(uploads[1].where))
    ai = replace(ai, provider=Recording(provider, tmp_path))
    result = extraction.run(
        uploads, ai, Decimal(1), pages_of=pages_of, sleep=lambda _: None, max_calls=2
    )
    assert result.stopped == f"--max-calls reached at {uploads[1].where}"  # the failed one counts
    assert len(provider.requests) == 2


def test_the_exam_reports_only_totals() -> None:
    cases = extraction.cases_of("practice-exam")
    found = extraction.report(extraction.Run(), Ai(model=MODEL), cases, "test")
    assert found["failures"] is None and found["per_document"] is None


def test_a_replay_can_be_saved_under_a_new_name_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(command, "RESULTS", tmp_path)
    call = ["eval", "run", "--suite", "extraction", "--split", "practice", "--cases", "H04-H04",
            "--tag", "practice-h", "--model", "gemini-3.5-flash-lite",
            "--save-as", "new"]  # fmt: skip
    monkeypatch.setattr(extraction, "ROOT", tmp_path)
    monkeypatch.setattr(extraction, "_git", lambda *args: "")
    monkeypatch.setattr(sys, "argv", [*call, "--replay"])
    assert command.main() == 0
    saved = json.loads((tmp_path / "new.json").read_text("utf-8"))
    assert (saved["tag"], saved["documents"], saved["new_calls"]) == ("new", 3, 0)
    with pytest.raises(SystemExit, match="isn't used yet"):
        command.main()
    monkeypatch.setattr(sys, "argv", call)
    with pytest.raises(SystemExit, match="needs --replay"):
        command.main()
