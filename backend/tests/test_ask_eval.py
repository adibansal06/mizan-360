"""The suite of Ask Mizan, replayed from the stored answers: no call to an AI."""

import json

from eval import ask, retrieval
from sqlalchemy import Engine

from mizan.ai import Ai
from mizan.embeddings import ReplayEmbeddings
from mizan.listing import Filters, page
from mizan.llm import ReplayProvider

RESULTS = sorted(ask.RESULTS.glob("*.json"))


def test_the_questions_and_their_answers_fit_the_client(queue: Engine) -> None:
    listed = [case for split in ("dev", "final") for case in ask.cases(split)]
    assert (len(ask.cases("dev")), len(ask.cases("final"))) == (24, 9)
    assert len({case["id"] for case in listed}) == 33
    with ask.client(queue, ReplayEmbeddings(retrieval.ANSWERS)) as (db, _):
        rows, _next = page(db, Filters(doc_type="invoice"), limit=100)
    numbers = [str(row.document.document_number) for row in rows]
    assert len(numbers) == 22
    assert len({row.document.created_at for row in rows}) == 22  # no two share a place
    for case in listed:
        assert not {*(case["invoices"] or [])} - {*numbers}, case["id"]


def test_the_saved_results_are_what_the_code_gives_today(queue: Engine) -> None:
    assert [path.stem for path in RESULTS] == ["v1-dev", "v2-dev", "v2-final"]
    embeddings = ReplayEmbeddings(retrieval.ANSWERS)
    with ask.client(queue, embeddings) as (db, org_id):  # no tool can change it
        for path in RESULTS:
            saved = json.loads(path.read_text("utf-8"))
            prompt = path.stem.partition("-")[0]
            ai = Ai(ReplayProvider(ask.ANSWERS / prompt), saved["model"])
            found = ask.run(db, org_id, saved["split"], ai, prompt, embeddings)
            now = ask.report(saved["split"], ai, prompt, found)
            assert json.loads(json.dumps(now)) == saved, path.stem
            assert "all synthetic" in ask.as_text(now)
