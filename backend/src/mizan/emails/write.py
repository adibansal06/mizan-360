"""The text of an email. Code writes everything but the short text in the middle, and has a fixed
text of its own for when the AI can't.

What the check of the AI's text can't prove: that a sentence means the same as the facts, such as
which of two quantities is the higher one. That's why the full list of facts stands below it.
"""

import hashlib
import json
import re
import secrets
from collections.abc import Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from functools import lru_cache
from importlib.resources import files
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mizan.ai import Ai
from mizan.emails.facts import About, Problem
from mizan.emails.states import Request, TemplateBecause
from mizan.external import CallFailed, call_external
from mizan.investigation.ask import Ledger
from mizan.investigation.check import unsupported
from mizan.jobs import TransientError
from mizan.llm import LLMRequest, LLMResult, Text, worst_cost
from mizan.llm_calls import BudgetExceeded

PROMPT = "v1"
PURPOSE = "email_draft"
MAX_TOKENS = 2000  # the model's thinking, and a few sentences
LONGEST_TEXT = 1200  # of the AI's
LONGEST_SUBJECT = 200

# Without 0, O, 1, I and L, which look alike when a person searches for it.
_LETTERS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def new_reference() -> str:
    """Such as MZ-7F3K2. Always with a digit, so that it is read as a name and not as a word."""
    middle = "".join(secrets.choice(_LETTERS) for _ in range(4))
    return f"MZ-{secrets.choice(_LETTERS[:8])}{middle}"


# ---- What code writes ----


def _where(problem: Problem) -> str:
    return f"{problem.topic} on line {problem.line}" if problem.line else problem.topic


def subject(about: About, reference: str) -> str:
    topics = list(dict.fromkeys(_where(problem) for problem in about.problems))
    # No count: it would be a number that isn't in the case.
    what = topics[0] if len(topics) == 1 else f"{topics[0]} and other points"
    order = f", purchase order {about.order}" if about.order else ""
    return " ".join(f"Invoice {about.invoice}{order}: {what} ({reference})".split())


def _heading(problem: Problem) -> str:
    if problem.line is None:
        return problem.topic[:1].upper() + problem.topic[1:]
    return f"Line {problem.line}" + (f", {problem.item}" if problem.item else "")


def facts(about: About) -> str:
    """The list in the email. The AI gets the same one."""
    lines = [f"Invoice: {about.invoice}"]
    if about.order:
        lines.append(f"Purchase order: {about.order}")
    if about.receipts:
        lines.append(f"Goods receipt: {', '.join(about.receipts)}")
    for problem in about.problems:
        lines += ["", _heading(problem)]
        lines += [f"- {row.label}: {row.value}" for row in problem.rows]
    return "\n".join(lines)


def body(about: About, text: str, reference: str, person: str) -> str:
    greeting = f"Dear {about.vendor} team," if about.vendor else "Dear Sir or Madam,"
    parts = [greeting, text.strip(), facts(about), f"Our reference: {reference}",
             f"Kind regards,\n{person}\nAccounts Payable"]  # fmt: skip
    return "\n\n".join(parts) + "\n"


def sha256(recipient: str, subject: str, body: str) -> str:
    """Of exactly what is sent. As JSON, so that moving a word from one to the other changes it."""
    return hashlib.sha256(json.dumps([recipient, subject, body]).encode()).hexdigest()


class _Missing(StrEnum):
    """What the vendor only has to tell us. "Please explain" would be a riddle then."""

    ORDER_NUMBER = "Could you please tell us the purchase order number for this invoice?"
    DETAILS = "Could you please confirm the missing or unclear details below?"


def _missing(about: About, request: Request) -> _Missing | None:
    """Null: another request, or something else is wrong as well."""
    kinds = {problem.rule for problem in about.problems}
    if request is not Request.EXPLAIN or not kinds <= {"no_order_number", "missing_value"}:
        return None
    return _Missing.ORDER_NUMBER if kinds == {"no_order_number"} else _Missing.DETAILS


_ASKS = {
    Request.EXPLAIN: "Could you please check this and explain it to us?",
    Request.CORRECTED_INVOICE: "Could you please check this and send us a corrected invoice?",
    Request.CREDIT_NOTE: "Could you please check this and send us a credit note for the"
    " difference?",
}


def template(about: About, request: Request) -> str:
    """Our own text. It names no value, because they all stand below it."""
    compared = " with our purchase order" if about.order else ""
    compared += " and goods receipt" if about.order and about.receipts else ""
    what = ", ".join(dict.fromkeys(_where(problem) for problem in about.problems))
    return (
        f"We have checked invoice {about.invoice}{compared}, and we need your help with this:"
        f" {what}. You will find the details below.\n\n{_missing(about, request) or _ASKS[request]}"
    )


# ---- The check of the AI's text ----


_BANK = re.compile(
    r"\b(?:bank\w*|ifsc|iban|swift code|upi|neft|rtgs|imps|beneficiary|a/c"
    r"|account (?:number|no|name|details))\b"
)
_LINK = re.compile(
    r"https?:|www\.|\bclick\b|@|\b[a-z0-9-]+\.(?:com|in|org|net|io|co|info|biz|xyz|link|app)\b"
)
_BLAME = re.compile(
    r"\b(?:fault|blame\w*|mistak\w*|errors?|erroneous\w*|wrong\w*|incorrect\w*|careless\w*"
    r"|neglig\w*|fail(?:ed|ure|s)?|over-?(?:charg|bill)\w*|cheat\w*|fraud\w*|dishonest\w*"
    r"|improper\w*|unacceptable|violat\w*|breach\w*)\b"
)
# Stricter than in an explanation, where "not approved yet" is allowed: a supplier reads a promise
# or a refusal in any of these words.
_DECISION = re.compile(
    r"\b(?:approv\w*|reject\w*|declin\w*|refus\w*|accept (?:the|this|your) invoice|pay|pays|paying"
    r"|paid|payments?|payable|unpaid|remit\w*|settl\w*|withh[eo]ld\w*|on hold"
    r"|(?:clear|cleared|release|released|process|processed) (?:for|the|this|your)"
    r"(?: \w+)? ?(?:invoice|amount|payment)?)\b"
)
_NOT_ONLY_TEXT = re.compile(
    r"\b(?:dear|hello|regards|sincerely|faithfully|subject:)|[\[\]{}<>*#]|^\s*[-•]", re.MULTILINE
)
_CREDIT = re.compile(r"\bcredit(?:[ -]?notes?)?\b")
_CORRECTED = re.compile(
    r"\b(?:corrected|revised|amended|updated|new|replacement|fresh) (?:\w+ ){0,2}"
    r"(?:invoice|copy|version)\b|\b(?:correct|revise|amend|reissue|re-issue) (?:\w+ ){0,2}invoice\b"
)
_EXPLAIN = re.compile(
    r"\b(?:explain\w*|explanation|clarif\w*|confirm\w*|let us know|tell us|inform us|share"
    r"|provide|advise)\b"
)


# In one sentence: a number that is only named isn't asked for.
_TELL = r"\b(?:confirm|clarify|provide|share|send|advise|tell us|let us know|inform us)\b[^.?!]*"
_ASKED = {
    _Missing.ORDER_NUMBER: re.compile(rf"{_TELL}\border number\b"),
    _Missing.DETAILS: re.compile(_TELL),
}


def _asks_for_missing(text: str, missing: _Missing) -> bool:
    return bool(_ASKED[missing].search(text)) and not re.search(r"\bexpla(?:in|nation)", text)


def _asks_for(text: str, request: Request) -> bool:
    """This request, and neither of the other two that ask for a document."""
    found = {
        Request.CREDIT_NOTE: bool(_CREDIT.search(text)),
        Request.CORRECTED_INVOICE: bool(_CORRECTED.search(text)),
    }
    if request is Request.EXPLAIN:
        return not any(found.values()) and bool(_EXPLAIN.search(text))
    return all(is_there == (kind is request) for kind, is_there in found.items())


def _known(about: About, reference: str | None = None) -> dict[str, Any]:
    items = [problem.item for problem in about.problems if problem.item]
    numbers = [about.invoice, about.order, *about.receipts, reference, about.vendor]
    return {"facts": [facts(about)], "names": [n for n in numbers if n], "free": items}


def problems_in(text: str, about: About, request: Request) -> list[str]:
    """Why the AI's text can't be used. Empty: it can."""
    found = [
        f"{each.code}: {each.detail}" if each.detail else each.code
        for each in unsupported(text, **_known(about))
    ]
    lower = " ".join(text.casefold().split())
    for name, pattern in (
        ("bank_details", _BANK), ("link", _LINK), ("blame", _BLAME), ("decision", _DECISION),
    ):  # fmt: skip
        if match := pattern.search(lower):
            found.append(f"{name}: {match[0]}")
    if _NOT_ONLY_TEXT.search(text.casefold()):
        found.append("not_only_the_text")
    missing = _missing(about, request)
    if not _asks_for(lower, request) or (missing and not _asks_for_missing(lower, missing)):
        found.append("another_request")
    if len(text) > LONGEST_TEXT:
        found.append("too_long")
    return found


def numbers_not_in_case(subject: str, text: str, about: About, reference: str) -> list[str]:
    """In what a person wrote. Only a warning, because a person may know more."""
    codes = ("number_not_found", "number_in_words", "other_digits")
    return [
        each.detail
        for each in unsupported(f"{subject}\n{text}", **_known(about, reference))
        # "One" is mostly no number: "the one on line 2".
        if each.code in codes and each.detail and each.detail != "one"
    ]


# ---- Asking the AI ----


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=5000)


@dataclass(frozen=True)
class Written:
    text: str
    template_because: TemplateBecause | None = None  # null: the AI wrote it
    refused: tuple[tuple[str, ...], ...] = ()  # why, for each text of the AI's that was refused


@lru_cache
def _prompt(name: str) -> str:
    return (files("mizan") / "prompts" / "email" / f"{name}.md").read_text("utf-8")


def prompt_version(name: str = PROMPT) -> str:
    return f"email/{name}-{hashlib.sha256(_prompt(name).encode()).hexdigest()[:8]}"


_REQUESTS = {
    Request.EXPLAIN: "Ask the supplier to explain this. Don't ask for a corrected invoice or a"
    " credit note.",
    Request.CORRECTED_INVOICE: "Ask the supplier for a corrected invoice. Don't mention a credit"
    " note.",
    Request.CREDIT_NOTE: "Ask the supplier for a credit note for the difference. Don't ask for"
    " another invoice.",
}


def first_request(ai: Ai, about: About, request: Request, prompt: str = PROMPT) -> LLMRequest:
    """No name of a vendor or a person, no address and no reference: the AI doesn't need them."""
    assert ai.model is not None  # noqa: S101 - `write` checks it
    asked = _REQUESTS[request]
    if missing := _missing(about, request):
        asked = f"Ask the supplier for exactly this: {missing} Don't ask for anything else, and"
        asked += " don't ask them to explain."
    case = f"<facts>\n{_no_tags(facts(about))}\n</facts>\n\n<request>\n{asked}\n"
    return LLMRequest(
        model=ai.model, effort=ai.effort, system=_prompt(prompt),
        content=[Text(f"{case}</request>")],
        schema={
            "type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"],
            "additionalProperties": False,
        },
        max_tokens=MAX_TOKENS,
    )  # fmt: skip


def _no_tags(text: str) -> str:
    return text.replace("<", "(").replace(">", ")")


def write[Call](
    ai: Ai, ledger: Ledger[Call], about: About, request: Request, prompt: str = PROMPT
) -> Written:
    """Always gives a text that may be sent: the AI's if it passes the check, or else ours."""
    refused: list[tuple[str, ...]] = []

    def ours(because: TemplateBecause) -> Written:
        return Written(template(about, request), because, tuple(refused))

    if ai.provider is None or ai.model is None:
        return ours(TemplateBecause.AI_NOT_CONFIGURED)
    question = first_request(ai, about, request, prompt)
    asked = question
    for _ in range(2):
        try:
            text = _one_answer(ai, ledger, asked)
        except BudgetExceeded:
            return ours(TemplateBecause.BUDGET_EXCEEDED)
        except TransientError:
            return ours(TemplateBecause.AI_UNAVAILABLE)
        except CallFailed as exc:
            is_ours = exc.kind == "not_authorised"
            return ours(
                TemplateBecause.AI_NOT_CONFIGURED if is_ours else TemplateBecause.AI_UNAVAILABLE
            )
        problems = ["the answer doesn't fit the form"]
        if text is not None:
            problems = problems_in(text, about, request)
        if text is not None and not problems:
            return Written(text, None, tuple(refused))
        refused.append(tuple(problems))
        asked = _corrected(question, problems)
    return ours(TemplateBecause.CHECK_FAILED)


def _one_answer[Call](ai: Ai, ledger: Ledger[Call], request: LLMRequest) -> str | None:
    """Null: it breaks the form."""
    provider = ai.provider
    assert provider is not None  # noqa: S101 - `write` checks it
    call = ledger.reserve(request, worst_cost(request))
    result = call_external(
        "llm", PURPOSE, lambda: provider.generate_structured(request),
        finish=lambda outcome: ledger.finish(call, request, outcome),
        unavailable="ai_unavailable", fault=ai.fault,
        bad_output=lambda: LLMResult('{"planned": "fault"', "end_turn", 0, 0),
    )  # fmt: skip
    if result.stop_reason != "end_turn":
        return None
    try:
        text = _Answer.model_validate_json(result.text).text
    except ValidationError:
        return None
    lines = (" ".join(line.split()) for line in text.replace("\x00", "").splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() or None


def _corrected(request: LLMRequest, problems: Sequence[str]) -> LLMRequest:
    listed = "\n".join(f"- {problem}" for problem in problems)
    again = f"An earlier text was refused by the program:\n{listed}\nWrite the whole text again."
    return replace(request, content=[*request.content, Text(again)])
