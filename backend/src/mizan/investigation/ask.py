"""Asks the AI to explain the evidence: one call, and one more only if the answer breaks the form.

Knows nothing about the database, so the eval runner uses exactly the same code as the worker.
"""

import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import replace
from decimal import Decimal
from functools import lru_cache
from importlib.resources import files
from typing import Protocol

from mizan.ai import Ai
from mizan.external import Outcome, call_external
from mizan.investigation.answer import Answer, BadAnswer, parse_answer, schema
from mizan.investigation.evidence import Pack, PolicyText, RuleReason, Value, words
from mizan.llm import LLMRequest, LLMResult, Text, worst_cost

PROMPT = "v2"
PURPOSE = "investigation"
UNAVAILABLE = "ai_unavailable"
MAX_TOKENS = 4000  # the model's thinking, and an answer of the longest useful length


class SchemaFailed(Exception):
    """Two answers in a row broke the form."""


class Ledger[Call](Protocol):
    def reserve(self, request: LLMRequest, worst: Decimal) -> Call: ...
    def finish(self, call: Call, request: LLMRequest, outcome: Outcome[LLMResult]) -> None: ...


@lru_cache
def _prompt(name: str) -> str:
    return (files("mizan") / "prompts" / "investigation" / f"{name}.md").read_text("utf-8")


def prompt_version(name: str = PROMPT) -> str:
    """The file's name and the start of its hash, so an edited file can't pass as the old one."""
    return f"investigation/{name}-{hashlib.sha256(_prompt(name).encode()).hexdigest()[:8]}"


def ask[Call](ai: Ai, ledger: Ledger[Call], pack: Pack, prompt: str = PROMPT) -> Answer:
    provider = ai.provider
    assert provider is not None  # noqa: S101 - the caller checks; narrows the type for mypy

    def send(request: LLMRequest) -> Answer:
        call = ledger.reserve(request, worst_cost(request))
        result = call_external(
            "llm",
            PURPOSE,
            lambda: provider.generate_structured(request),
            finish=lambda outcome: ledger.finish(call, request, outcome),
            unavailable=UNAVAILABLE,
            fault=ai.fault,
            bad_output=lambda: LLMResult('{"planned": "fault"', "end_turn", 0, 0),
        )
        if result.stop_reason != "end_turn":
            raise BadAnswer([f"the answer stopped early: {result.stop_reason}"])
        return parse_answer(result.text)

    question = first_request(ai, pack, prompt)
    try:
        return send(question)
    except BadAnswer as exc:
        problems = exc.problems
    try:
        return send(_corrected(question, problems))
    except BadAnswer:
        raise SchemaFailed from None


def first_request(ai: Ai, pack: Pack, prompt: str = PROMPT) -> LLMRequest:
    """The fixed text first and the case last, so that the provider can use its start again."""
    assert ai.model is not None  # noqa: S101 - as in ask
    return LLMRequest(
        model=ai.model,
        effort=ai.effort,
        system=_prompt(prompt),
        content=[Text(case_text(pack))],
        schema=schema(),
        max_tokens=MAX_TOKENS,
    )


def _corrected(request: LLMRequest, problems: Sequence[str]) -> LLMRequest:
    note = "An earlier answer couldn't be used:\n" + "\n".join(f"- {p}" for p in problems)
    again = Text(f"{note}\nGive the whole answer again, in the form.")
    return replace(request, content=[*request.content, again])


# ---- The case ----

# A document can't close its own block, or open another: no tag can be written inside one.
_NO_TAGS = str.maketrans({"<": "‹", ">": "›", "\uff1c": "‹", "\uff1e": "›"})  # noqa: RUF001


def case_text(pack: Pack) -> str:
    blocks = [_block(reason.id, (), _reason(reason)) for reason in pack.reasons]
    blocks += [_block(value.id, value.about, _value(value)) for value in pack.values]
    blocks += [_block(policy.id, policy.about, _policy(policy)) for policy in pack.policies]
    if pack.missing:
        missing = "\n".join(f"- {_safe(each.text)}" for each in pack.missing)
        blocks.append(f"<missing>\n{missing}\n</missing>")
    return "\n\n".join([*blocks, "Explain this result in the form."])


def _block(id: str, about: Iterable[str], lines: Iterable[str]) -> str:
    """Only our own ids stand in the tag. Everything from a document is inside."""
    reasons = f' about="{" ".join(about)}"' if about else ""
    body = "\n".join(map(_safe, lines))
    return f'<evidence id="{id}"{reasons}>\n{body}\n</evidence>'


def _safe(text: str) -> str:
    return " ".join(text.translate(_NO_TAGS).split())


def _reason(reason: RuleReason) -> list[str]:
    lines = [f"Reason found by the rules: {words(reason.rule or reason.code or '')}"]
    lines.append(reason.sentence)
    if reason.difference is not None:
        lines.append(f"Difference: {reason.difference}")
    return lines


def _value(value: Value) -> list[str]:
    kinds = {"purchase_order": "purchase order", "goods_receipt": "goods receipt"}
    where = [f"{kinds.get(value.document_type, 'invoice')} {value.number or 'without a number'}"]
    if value.page is not None:
        where.append(f"page {value.page}")
    if value.line is not None:
        where.append(f"line {value.line}" if value.line_kind == "line" else "an extra charge")
    unit = f" ({value.currency})" if value.kind in ("money", "price") and value.currency else ""
    printed = "nothing" if value.text is None else value.text
    lines = [f"From {', '.join(where)}", f"{words(value.name)}{unit}, as printed: {printed}"]
    if value.changed_by_person:
        now = "it isn't printed" if value.value is None else value.value
        lines.append(f"Changed by a person. It counts as: {now}")
    elif not value.is_certain:
        lines.append("Not certain: a person must check this value")
    return lines


def _policy(policy: PolicyText) -> list[str]:
    whose = "Agreement with this supplier" if policy.for_vendor else "Policy for all suppliers"
    return [
        f"{whose}: {policy.title}, version {policy.version}, page {policy.page}",
        policy.heading,
        policy.text,
    ]
