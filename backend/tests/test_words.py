"""The screens show words, never our codes. A code without words would only say "another check"."""

import re
from pathlib import Path

import pytest

from mizan.ask import blocks, tools
from mizan.config import REPO_ROOT
from mizan.extraction import check, evidence, parse
from mizan.metrics import Acts
from mizan.reconciliation import engine

assert REPO_ROOT is not None
WORDS = (REPO_ROOT / "frontend" / "src" / "words.ts").read_text("utf-8")


def written_in(module_file: str | None, pattern: str) -> set[str]:
    assert module_file is not None
    return set(re.findall(rf'"({pattern})"', Path(module_file).read_text("utf-8")))


PROBLEMS = (
    {"not_present", "illegible"}
    | written_in(parse.__file__, r"(?:invalid|ambiguous|unknown|no)_\w+")
    | written_in(evidence.__file__, r"wrong_\w+|\w+_unreadable|\w+_not_found")
    | written_in(check.__file__, r"no_such_\w+")
)


def test_the_codes_were_found() -> None:
    assert {"ambiguous_date", "wrong_column", "page_unreadable", "no_such_page"} <= PROBLEMS


@pytest.mark.parametrize(
    "code", sorted({*engine._IN_WORDS, *engine._NEED_AN_ORDER, *PROBLEMS})
)  # fmt: skip
def test_the_screens_have_words_for(code: str) -> None:
    assert re.search(rf"^  {code}: ", WORDS, re.MULTILINE)


@pytest.mark.parametrize("rule", engine._IN_WORDS)
def test_the_engine_uses_the_same_words(rule: str) -> None:
    assert f'  {rule}: "{engine._IN_WORDS[rule]}"' in WORDS


def written_as(name: str) -> str:
    """The value of one constant in words.ts, on one line."""
    found = re.search(rf"^export const {name}\b.*?^\}};", WORDS, re.MULTILINE | re.DOTALL)
    assert found
    return " ".join(found[0].split())


@pytest.mark.parametrize(
    ("name", "ours"),
    [
        ("ACTS", {blocks.ACTS[each] for each in (Acts.SUPPLIER, Acts.NOBODY)}),
        ("STEP", {words for each in blocks.STEP.values() for words in each}),
        ("NEXT", {*blocks.NEXT.values()}),
        ("STOPS", {*blocks.STOPS.values()}),
        ("ASK_FIRST", {*tools._ASK_FIRST.values()}),
    ],
)
def test_ask_mizan_uses_the_same_words(name: str, ours: set[str]) -> None:
    shown = written_as(name)
    assert [words for words in ours if f'"{words}"' not in shown] == []
