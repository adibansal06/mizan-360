"""Asks the AI to read one document: one call, and one more if the answer can't be used (G5).

Knows nothing about the database, so the eval runner uses exactly the same code as the worker.
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from importlib.resources import files
from typing import Protocol, TypeVar

from mizan.ai import Ai
from mizan.external import Outcome, call_external
from mizan.extraction.answer import Answer, BadAnswer, parse_answer, schema
from mizan.llm import Image, LLMRequest, LLMResult, Text, request_key, worst_cost

PROMPT = "v1"
UNAVAILABLE = "ai_unavailable"

# Room for the model's thinking, the header and the rows. A row has about 14 words, and Gemini uses
# 230 to 240 tokens for it (measured on D02, 27 Dec). The budget check assumes that all the room is
# used.
BASE_TOKENS = 3500
TOKENS_PER_WORD = 18
MAX_TOKENS = 32_000

_NAMES = {
    "invoice": "a supplier's invoice",
    "purchase_order": "a purchase order",
    "goods_receipt": "a goods receipt note",
}


class SchemaFailed(Exception):
    """Two answers in a row couldn't be used."""


@dataclass(frozen=True)
class PageInput:
    text: str
    image: bytes


@dataclass(frozen=True)
class SavedAnswer:
    result: LLMResult
    problems: list[str] | None  # None: usable


Call = TypeVar("Call")


class Ledger(Protocol[Call]):
    """Keeps to the budget and remembers what was paid for."""

    def reserve(self, request: LLMRequest, worst: Decimal) -> Call:
        """Raises if the call could cost more than is left. Otherwise counts its worst case."""

    def finish(self, call: Call, request: LLMRequest, outcome: Outcome[LLMResult]) -> None: ...

    def answers(self, key: str) -> Sequence[SavedAnswer]:
        """Earlier answers to the same question, oldest first."""

    def save(self, call: Call, key: str, answer: SavedAnswer) -> None: ...


@dataclass
class Reader[Call]:
    ai: Ai
    ledger: Ledger[Call]

    def read(self, doc_type: str, pages: Sequence[PageInput]) -> Answer:
        question = first_request(self.ai, doc_type, pages)
        key = request_key(question)
        saved = list(self.ledger.answers(key))
        if saved and saved[-1].problems is None:
            return parse_answer(saved[-1].result.text, doc_type)
        # After two bad answers, a person's Retry starts again from the beginning.
        problems = saved[-1].problems if len(saved) % 2 else None
        while True:
            request = _corrected(question, problems) if problems else question
            result, call = self._ask(request)
            try:
                if result.stop_reason != "end_turn":
                    raise BadAnswer([f"the answer stopped early: {result.stop_reason}"])
                answer = parse_answer(result.text, doc_type)
            except BadAnswer as exc:
                self.ledger.save(call, key, SavedAnswer(result, exc.problems))
                if problems:
                    raise SchemaFailed from None
                problems = exc.problems
            else:
                self.ledger.save(call, key, SavedAnswer(result, None))
                return answer

    def _ask(self, request: LLMRequest) -> tuple[LLMResult, Call]:
        provider = self.ai.provider
        assert provider is not None  # noqa: S101 - the caller checks; narrows the type for mypy
        call = self.ledger.reserve(request, worst_cost(request))
        result = call_external(
            "llm",
            "extraction",
            lambda: provider.generate_structured(request),
            finish=lambda outcome: self.ledger.finish(call, request, outcome),
            unavailable=UNAVAILABLE,
            fault=self.ai.fault,
            bad_output=lambda: LLMResult('{"planned": "fault"', "end_turn", 0, 0),
        )
        return result, call


@lru_cache
def _prompt() -> str:
    path = files("mizan") / "prompts" / "extraction" / f"{PROMPT}.md"
    return path.read_text("utf-8")


def prompt_version() -> str:
    """The file's name and the start of its hash, so an edited file can't pass as the old one."""
    return f"extraction/{PROMPT}-{hashlib.sha256(_prompt().encode()).hexdigest()[:8]}"


def _page_text(text: str) -> str:
    """Long gaps carry no meaning, but cost tokens."""
    lines = (line.rstrip() for line in text.splitlines())
    shorter = ("   ".join(part for part in line.split("   ") if part.strip()) for line in lines)
    return "\n".join(line for line in shorter if line).replace("</page", "< /page")


def first_request(ai: Ai, doc_type: str, pages: Sequence[PageInput]) -> LLMRequest:
    assert ai.model is not None  # noqa: S101 - as in Reader._ask
    content: list[Text | Image] = []
    for number, page in enumerate(pages, start=1):
        content += [Text(f"Picture of page {number}:"), Image(page.image)]
        content.append(Text(f'<page number="{number}">\n{_page_text(page.text)}\n</page>'))
    content.append(
        Text(f"The uploader says this is {_NAMES[doc_type]}. Fill in the form for that type.")
    )
    words = sum(len(page.text.split()) for page in pages)
    return LLMRequest(
        model=ai.model,
        effort=ai.effort,
        system=_prompt(),
        content=content,
        schema=schema(doc_type),
        max_tokens=min(BASE_TOKENS + TOKENS_PER_WORD * words, MAX_TOKENS),
    )


def _corrected(request: LLMRequest, problems: Sequence[str]) -> LLMRequest:
    note = "An earlier answer couldn't be used:\n" + "\n".join(f"- {p}" for p in problems)
    return LLMRequest(
        model=request.model,
        effort=request.effort,
        system=request.system,
        content=[*request.content, Text(f"{note}\nGive the whole answer again, in the form.")],
        schema=request.schema,
        max_tokens=request.max_tokens,
    )
