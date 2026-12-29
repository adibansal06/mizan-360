"""The search in the policies: what may be found at all, how it is ranked, and what happens when
the search by meaning fails."""

from datetime import date
from itertools import count
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from mizan.chunks import CHUNKER_VERSION
from mizan.db import scope_to_org
from mizan.embeddings import KIND, Embedder, Embedding
from mizan.external import CallFailed
from mizan.jobs import TransientError
from mizan.logging import configure_logging
from mizan.models import ChunkEmbedding, Document, TextChunk, Vendor
from mizan.search import MAX_QUESTION, Answer, Way, ranked, search
from tests.conftest import TEST_ORG
from tests.embeddings import about, make_embedder, pointing, result
from tests.test_isolation import add_org

QUESTION = "Which freight needs review?"
TODAY = date(2026, 12, 15)
FROM = date(2026, 4, 1)
_numbers = count()


def a_little_off(embedding: Embedding) -> Embedding:
    return (*embedding[:-1], 0.3)


def add_section(
    engine: Engine,
    words: str = "Freight needs review.",
    *,
    org_id: UUID = TEST_ORG,
    vendor_id: UUID | None = None,
    valid: tuple[date, date | None] = (FROM, None),
    heading: str = "1. Scope",
    embedding: Embedding | None = None,
    kind: dict[str, Any] | None = None,
) -> str:
    """One document with one section. Gives its title."""
    title = f"Document {next(_numbers)}"
    with Session(engine) as db, db.begin():
        scope_to_org(db, org_id)
        document = Document(
            doc_type="policy", sha256=title, file_name=title, byte_size=1, page_count=1
        )
        db.add(document)
        db.flush()
        chunk = TextChunk(
            document_id=document.id, chunker_version=CHUNKER_VERSION, position=1, page_no=3,
            title=title, heading=heading, text=words, document_version=2, valid_from=valid[0],
            valid_to=valid[1], vendor_id=vendor_id,
        )  # fmt: skip
        db.add(chunk)
        db.flush()
        db.add(
            ChunkEmbedding(
                chunk_id=chunk.id, text_hash="x", embedding=embedding or a_little_off(about(words)),
                **(KIND._asdict() | (kind or {})),
            )
        )  # fmt: skip
    return title


def add_vendor(engine: Engine, org_id: UUID = TEST_ORG) -> UUID:
    with Session(engine) as db, db.begin():
        scope_to_org(db, org_id)
        vendor = Vendor(name="X")
        db.add(vendor)
        db.flush()
        return vendor.id


def ask(
    engine: Engine,
    question: str = QUESTION,
    *,
    embedder: Embedder | None = None,
    org_id: UUID = TEST_ORG,
    vendor_id: UUID | None = None,
    on: date = TODAY,
) -> Answer:
    embedder = embedder or make_embedder()[0]
    return search(engine, org_id, embedder, question, vendor_id=vendor_id, on=on)


def titles(answer: Answer) -> list[str]:
    return [section.title for section in answer.sections]


# ---- The filters. In each test the forbidden section fits best, in both ways. ----

BEST = "Freight needs review. Freight needs review, and freight needs review."
EXACT = about(QUESTION)


def both_ways(engine: Engine, **asked: Any) -> list[list[str]]:
    """The titles with and without the search by meaning."""
    broken, _ = make_embedder(CallFailed("server_error", billed=False))
    return [titles(ask(engine, **asked)), titles(ask(engine, embedder=broken, **asked))]


def test_the_best_section_comes_first_without_a_filter_against_it(queue: Engine) -> None:
    weaker, best = add_section(queue), add_section(queue, BEST, embedding=EXACT)
    for found in both_ways(queue):
        assert found[0] == best, weaker


def test_another_clients_section_is_never_found(queue: Engine, owner_engine: Engine) -> None:
    other = add_org(owner_engine, "Other")
    ours, theirs = add_section(queue), add_section(queue, BEST, embedding=EXACT, org_id=other)
    assert both_ways(queue) == [[ours], [ours]]
    assert both_ways(queue, org_id=other) == [[theirs], [theirs]]


def test_the_sql_itself_names_the_client(queue: Engine, owner_engine: Engine) -> None:
    """As the owner, who skips row-level security: the filter must hold without it."""
    other = add_org(owner_engine, "Other")
    ours = add_section(queue)
    add_section(queue, BEST, embedding=EXACT, org_id=other)
    for vector in (about(QUESTION), None):
        with Session(owner_engine) as db:
            found = ranked(db, TEST_ORG, QUESTION, vector, vendor_id=None, on=TODAY)
        assert [section.title for section in found] == [ours]


def test_only_the_version_that_is_valid_on_that_day(queue: Engine) -> None:
    new = add_section(queue, valid=(FROM, None))
    old = add_section(queue, BEST, embedding=EXACT, valid=(date(2025, 4, 1), date(2026, 3, 31)))
    coming = add_section(queue, BEST, embedding=EXACT, valid=(date(2027, 4, 1), None))
    for on, right in (
        (TODAY, new),
        (date(2026, 4, 1), new),  # the first day
        (date(2026, 3, 31), old),  # the last day
        (date(2026, 3, 15), old),
        (date(2027, 4, 1), coming),
    ):
        assert all(found[0] == right for found in both_ways(queue, on=on)), on
        wrong = {new, old, coming} - {right, new if on >= FROM else None}
        assert all(wrong.isdisjoint(found) for found in both_ways(queue, on=on)), on
    assert both_ways(queue, on=date(2025, 3, 31)) == [[], []]


def test_a_vendors_document_is_found_only_for_that_vendor(queue: Engine) -> None:
    vendor, other = add_vendor(queue), add_vendor(queue)
    general, agreement = (
        add_section(queue),
        add_section(queue, BEST, embedding=EXACT, vendor_id=vendor),
    )
    assert both_ways(queue) == [[general], [general]]
    assert both_ways(queue, vendor_id=other) == [[general], [general]]
    assert both_ways(queue, vendor_id=uuid4()) == [[general], [general]]
    assert [found[0] for found in both_ways(queue, vendor_id=vendor)] == [agreement] * 2


@pytest.mark.parametrize("other", [{"model": "another-model"}, {"text_format": "search-0"}])
def test_embeddings_of_another_kind_are_never_compared(queue: Engine, other: Any) -> None:
    add_section(queue, "Nothing in common.", embedding=about(QUESTION), kind=other)
    answer = ask(queue)
    assert answer.sections == []
    assert answer.keyword_only  # that section can't be found by its meaning yet


# ---- Ranking ----


def test_what_comes_back(queue: Engine) -> None:
    title = add_section(queue, "Freight needs review.\nAlways.", heading="7. Extra charges")
    [section] = ask(queue).sections
    assert (section.title, section.version, section.page_no) == (title, 2, 3)
    assert (section.heading, section.text) == (
        "7. Extra charges",
        "Freight needs review.\nAlways.",
    )
    assert (section.valid_from, section.valid_to) == (FROM, None)


def test_each_section_says_how_it_was_found(queue: Engine) -> None:
    question = "haulage rules"
    both = add_section(queue, "Haulage rules are here.")
    meaning = add_section(queue, "Freight needs review.")
    words = add_section(queue, "The rules of haulage.", embedding=pointing(9))
    found = {section.title: section.found_by for section in ask(queue, question).sections}
    assert found == {both: Way.BOTH, meaning: Way.MEANING, words: Way.WORDS}
    assert titles(ask(queue, question))[0] == both  # found twice beats found once


def test_at_most_five(queue: Engine) -> None:
    for _ in range(7):
        add_section(queue)
    assert len(ask(queue).sections) == 5


def test_nothing_suitable_is_an_answer(queue: Engine) -> None:
    add_section(queue)
    answer = ask(queue, "Who waters the plants in July?")
    assert answer == Answer([], keyword_only=False)


def test_without_any_document_google_is_not_asked(queue: Engine) -> None:
    embedder, fake = make_embedder()
    assert ask(queue, embedder=embedder) == Answer([], keyword_only=False)
    assert fake.requests == []


# ---- When the search by meaning doesn't work (G12) ----


@pytest.mark.parametrize(
    "embedder",
    [
        Embedder(),  # no key
        make_embedder(CallFailed("timeout", billed=True))[0],
        make_embedder(CallFailed("not_authorised", billed=False))[0],
        make_embedder(result([]))[0],
        make_embedder(daily_budget=0)[0],
        make_embedder(fault="embedding:timeout")[0],
        make_embedder(fault="embedding:429")[0],
        make_embedder(fault="embedding:500")[0],
    ],
)
def test_the_words_still_answer_and_it_says_so(queue: Engine, embedder: Embedder) -> None:
    title = add_section(queue)
    answer = ask(queue, "freight review", embedder=embedder)
    assert (titles(answer), answer.keyword_only) == ([title], True)
    assert answer.sections[0].found_by is Way.WORDS


def test_a_section_without_an_embedding_makes_it_keyword_only(queue: Engine) -> None:
    """Otherwise nobody would know that one section was passed over."""
    add_section(queue, kind={"model": "older"})
    add_section(queue)
    embedder, fake = make_embedder()
    answer = ask(queue, "freight review", embedder=embedder)
    assert answer.keyword_only and len(answer.sections) == 2
    assert fake.requests == []


def test_a_fault_of_ours_is_not_hidden(queue: Engine) -> None:
    add_section(queue)
    with pytest.raises(KeyError):
        ask(queue, embedder=make_embedder(KeyError("bug"))[0])
    assert issubclass(TransientError, Exception)


# ---- Any question at all ----


@pytest.mark.parametrize(
    "question",
    [
        "'; DROP TABLE text_chunks; --",
        "freight' | 'x & !y:* <-> (",
        "a&b=c https://x.example/a&b?c=d|e \\ \\' \"",
        ":org_id :vector %s %(x)s {0} $1",
        "\0freight\0",
        "half a pair \ud83d freight",
        "₹ भाड़ा 運賃 🚚 freight",
        "the of and",
        "!!! ??? ...",
        "freight " * 5000,
        "x" * 100_000,
    ],
)
def test_a_question_is_only_text(queue: Engine, question: str) -> None:
    title = add_section(queue)
    embedder, fake = make_embedder()
    answer = ask(queue, question, embedder=embedder)
    assert set(titles(answer)) <= {title}
    assert len(fake.texts[0]) <= MAX_QUESTION + 40
    with queue.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('text_chunks') IS NOT NULL"))


@pytest.mark.parametrize("question", ["", "   ", "\n\t", "\0"])
def test_an_empty_question_finds_nothing_and_costs_nothing(queue: Engine, question: str) -> None:
    add_section(queue)
    embedder, fake = make_embedder()
    assert ask(queue, question, embedder=embedder) == Answer([], keyword_only=False)
    assert fake.requests == []


def test_the_same_question_is_sent_once_for_each_client(
    queue: Engine, owner_engine: Engine
) -> None:
    other = add_org(owner_engine, "Other")
    add_section(queue)
    add_section(queue, org_id=other)
    embedder, fake = make_embedder()
    for _ in range(2):
        for org_id in (TEST_ORG, other):
            assert len(ask(queue, embedder=embedder, org_id=org_id).sections) == 1
    assert fake.texts == [f"task: search result | query: {QUESTION}"] * 2


def test_the_question_is_never_logged(queue: Engine, capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("DEBUG")
    add_section(queue)
    ask(queue, "freight of a secret supplier")
    ask(queue, "freight of a secret supplier", embedder=Embedder())
    output = capsys.readouterr()
    assert "policy_search" in output.out and "keyword_search_only" in output.out
    assert "secret supplier" not in output.out + output.err
    assert "needs review" not in output.out + output.err
