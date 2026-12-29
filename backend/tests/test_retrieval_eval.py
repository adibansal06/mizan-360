"""The retrieval suite, replayed from stored embeddings: no call to Google, and the same result as
the one that is saved."""

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from eval import retrieval
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from mizan.embeddings import EmbeddingRequest, ReplayEmbeddings
from mizan.search import Way
from tests.embeddings import FakeEmbeddings


def saved(split: str) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((retrieval.RESULTS / f"{split}.json").read_text("utf-8"))
    return result


@pytest.mark.parametrize("split", ["dev", "eval"])
def test_the_saved_result_is_what_the_search_gives_today(queue: Engine, split: str) -> None:
    provider = ReplayEmbeddings(retrieval.ANSWERS)
    with Session(queue) as db:
        client = retrieval.prepare(db, provider)
        asked = retrieval.embedded(retrieval.questions(split), provider)
        found = retrieval.report(client, split, asked)
        assert retrieval.without_times(found) == retrieval.without_times(saved(split))
        assert f"{len(asked)} questions" in retrieval.as_text(found)
    with queue.connect() as conn:  # nothing of it stays
        assert conn.scalar(text("SELECT count(*) FROM orgs WHERE name LIKE 'Retrieval%'")) == 0


def test_the_score_counts_what_it_says(queue: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    provider = ReplayEmbeddings(retrieval.ANSWERS)
    places = {"A": 1, "B": 3, "C": 4, "D": 0}
    questions: list[dict[str, Any]] = [{"id": name, "document": "x"} for name in places]
    questions += [{"id": "E", "document": None}, {"id": "F", "document": None}]
    monkeypatch.setattr(
        retrieval, "find", lambda _, each, *__: [] if each[0]["id"] in "DE" else [1]
    )
    monkeypatch.setattr(
        retrieval, "place_of_the_right_one", lambda _, q, __: places.get(q["id"], 0)
    )
    with Session(queue) as db:
        client = retrieval.prepare(db, provider)
    score = retrieval.score(client, [(q, ()) for q in questions], Way.BOTH)
    assert (score["right_one_first"], score["right_one_in_first_three"]) == (1, 2)
    assert score["mrr"] == round((1 + 1 / 3 + 1 / 4) / 4, 3)
    assert (score["rightly_nothing_suitable"], score["wrongly_nothing_suitable"]) == (1, 1)
    assert score["wrongly_found_something"] == ["F"]


def test_real_calls_are_counted_and_limited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(retrieval, "CALLS", tmp_path / "calls.jsonl")
    fake = FakeEmbeddings()
    counted = retrieval.Counted(fake, max_calls=2)
    counted.embed(EmbeddingRequest(["a", "b"]))
    fake.steps = [ValueError("a failed call counts too")]
    with pytest.raises(ValueError, match="counts too"):
        counted.embed(EmbeddingRequest(["c"]))
    with pytest.raises(SystemExit, match="2 real calls"):
        counted.embed(EmbeddingRequest(["d"]))
    assert Counter(call["status"] for call in retrieval.calls()) == {"ok": 1, "failed": 1}
