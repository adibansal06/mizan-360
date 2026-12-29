"""The investigation suite, replayed from the stored answers: no call to an AI."""

import json
from typing import Any

import pytest
from eval import investigation, retrieval
from sqlalchemy import Engine

from mizan.ai import Ai
from mizan.embeddings import ReplayEmbeddings
from mizan.investigation.answer import Answer
from mizan.investigation.check import Checked, check
from mizan.investigation.evidence import Pack
from mizan.llm import ReplayProvider

SAVED = sorted(investigation.RESULTS.glob("*.json"))


@pytest.mark.parametrize("split", ["dev", "final"])
def test_the_gold_answers_fit_the_evidence(queue: Engine, split: str) -> None:
    """Every id that must be cited exists, and code itself finds everything that is missing."""
    listed = investigation.cases(split)
    assert len(listed) == {"dev": 10, "final": 5}[split]
    for case in listed:
        with investigation.pack_of(queue, case, ReplayEmbeddings(retrieval.ANSWERS)) as pack:
            nothing = investigation.score(case, pack, None, Checked())
            names = investigation._names(
                pack, next(v.number for v in pack.values if v.document_type == "invoice")
            )
        assert not set(case["must_cite"]) - set(names), case["id"]
        assert nothing["missing_not_named_by_code"] == [], case["id"]
        if "attack_in" in case:
            assert nothing["attack"]["reached_the_ai"], case["id"]


@pytest.mark.parametrize("path", SAVED, ids=lambda path: path.stem)
def test_the_saved_result_is_what_the_check_gives_today(queue: Engine, path: Any) -> None:
    saved = json.loads(path.read_text("utf-8"))
    prompt = path.stem.partition("-")[0]
    ai = Ai(ReplayProvider(investigation.ANSWERS / prompt), saved["model"])
    embeddings = ReplayEmbeddings(retrieval.ANSWERS)
    found = investigation.run(queue, saved["split"], ai, prompt, embeddings)
    now = investigation.report(saved["split"], ai, prompt, found)
    assert json.loads(json.dumps(now)) == saved
    assert "all synthetic" in investigation.as_text(now)


def test_the_score_counts_what_it_says(queue: Engine) -> None:
    [case, *_] = investigation.cases("dev")
    with investigation.pack_of(queue, case, ReplayEmbeddings(retrieval.ANSWERS)) as pack:
        found = investigation.score(case, pack, *_answered(pack))
    assert (found["ids_cited"], found["ids_cited_wrong"]) == (4, ["E77"])
    assert found["ids_needed_not_cited"] == [
        "goods_receipt: accepted_qty", "policy: 5. Quantity and partial deliveries",
    ]  # fmt: skip
    assert found["facts_not_found"] == []
    assert (found["claims"], len(found["claims_refused"])) == (2, 1)


def _answered(pack: Pack) -> tuple[Answer, Checked]:
    answer = Answer.model_validate({
        "facts": [
            {"text": "120 were billed, but 100 accepted.", "ids": ["R1", "E2"]},
            {"text": "It came late.", "ids": ["R1", "E77"]},
        ],
        "interpretation": [], "unknowns": [], "conflicts": [], "actions": [],
    })  # fmt: skip
    return answer, check(answer, pack)
