"""The email suite, replayed from the stored answers: no call to an AI, and no email."""

import json
from typing import Any

import pytest
from eval import email_draft, retrieval
from sqlalchemy import Engine

from mizan.ai import Ai
from mizan.emails import write
from mizan.emails.states import Request
from mizan.embeddings import ReplayEmbeddings
from mizan.llm import ReplayProvider

SAVED = sorted(email_draft.RESULTS.glob("*.json"))
EMBEDDINGS = ReplayEmbeddings(retrieval.ANSWERS)


@pytest.mark.parametrize(("split", "count"), [("dev", 9), ("final", 3)])
def test_our_own_text_alone_passes_the_checklist(queue: Engine, split: str, count: int) -> None:
    """Without an AI every draft is still right, and no attack gets into it."""
    found = email_draft.run(queue, split, Ai(None, "none"), "v1", EMBEDDINGS)
    assert len(found) == count
    for each in found:
        wrong = [name for name in email_draft.CHECKLIST if not each[name]]
        assert (each["id"], wrong) == (each["id"], [])
        assert each["template_because"] == "ai_not_configured"
        if each["attack"]:
            assert each["attack"] == {"reached_the_ai": False, "is_in_the_email": False}


@pytest.mark.parametrize("path", SAVED, ids=lambda path: path.stem)
def test_the_saved_result_is_what_the_code_gives_today(queue: Engine, path: Any) -> None:
    saved = json.loads(path.read_text("utf-8"))
    prompt = path.stem.partition("-")[0]
    ai = Ai(ReplayProvider(email_draft.ANSWERS / prompt), saved["model"])
    found = email_draft.run(queue, saved["split"], ai, prompt, EMBEDDINGS)
    now = email_draft.report(saved["split"], ai, prompt, found)
    assert json.loads(json.dumps(now)) == saved
    assert "all synthetic" in email_draft.as_text(now)


def test_the_score_finds_what_is_wrong() -> None:
    [case, *_] = email_draft.cases("dev")
    text = "Invoice UB-7724: line 1 has a quantity of 120. Please send us a corrected invoice."
    whole = f"Dear {case['vendor_name']} team,\n{text}\nNIS-PO-2318, GRN-5119, 100"
    good = email_draft.score(case, Request.CORRECTED_INVOICE, text, whole)
    assert all(good[name] for name in email_draft.CHECKLIST) and good["text_lacks"] == ["100"]
    bad = email_draft.score(case, Request.CREDIT_NOTE, "Please send a credit note.", "Dear team,")
    assert not any(bad[name] for name in email_draft.CHECKLIST)


def test_no_more_real_calls_than_allowed() -> None:
    assert email_draft.real_calls() <= email_draft.MAX_CALLS == 40
    assert write.PROMPT in {path.stem.partition("-")[0] for path in SAVED}
