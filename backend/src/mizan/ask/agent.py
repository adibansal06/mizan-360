"""The agent of Ask Mizan: the AI chooses each next step after it has seen the last result.

A turn is one call. Its answer is one step, as plain JSON: use a tool, answer, ask back, or say that
it can't be done. Code runs the tool, checks the answer, and counts. Nothing in here can write: it
has the tools of mizan.ask.tools, which only read. It knows nothing about jobs and tables, so the
eval runner uses exactly the same code as the worker.
"""

import hashlib
import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import lru_cache
from importlib.resources import files
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import DBAPIError

from mizan.ai import Ai
from mizan.ask.blocks import ActionKind, Block, Result
from mizan.ask.check import MAX_CHOICES, AskedBack, Checked, Sentence, check, check_question
from mizan.ask.help import ROLE_NAMES, Topic
from mizan.ask.numbers import Measure
from mizan.ask.periods import Period
from mizan.ask.tools import ORDER, NewestOrOldest, NotPossible, Tool, Toolbox, parse_params
from mizan.external import call_external
from mizan.investigation.ask import Ledger, safe
from mizan.listing import DateOf, GroupBy
from mizan.llm import LLMRequest, LLMResult, Text, worst_cost
from mizan.metrics import Acts, Step, StoppedBy
from mizan.policy import Role

PROMPT = "v2"
PURPOSE = "ask"
UNAVAILABLE = "ai_unavailable"
MAX_TOKENS = 2000  # the model's thinking, and one step

MAX_TOOL_RUNS = 4
MAX_CALLS = 6
MAX_ERRORS = 1  # sent back to the AI. After another one it gets no more tools
MAX_SECONDS = 90
LAST_CALL_AFTER = 60  # seconds. Then it must answer with what it has
MAX_EARLIER = 3

_QUERY_CANCELED = "57014"  # Postgres: the time limit of a tool


class TookTooLong(Exception):
    """No answer within MAX_SECONDS."""


class Unusable(Exception):
    """The AI's answers broke the form."""


class Cannot(StrEnum):
    READ_ONLY = "read_only"
    NOT_ABOUT_MIZAN = "not_about_mizan"
    NO_TOOL_FOR_THIS = "no_tool_for_this"


class Kind(StrEnum):
    USE_TOOL = "use_tool"
    ANSWER = "answer"
    ASK_BACK = "ask_back"
    CANNOT = "cannot"


class Turn(BaseModel):
    """What the AI answers. Which fields count depends on `next`."""

    model_config = ConfigDict(extra="forbid")

    next: Kind
    tool: str | None = None
    params: dict[str, Any] | None = None
    sentences: list[Sentence] | None = Field(default=None, max_length=30)
    question: str | None = Field(default=None, max_length=1000)
    choices: list[str] | None = Field(default=None, max_length=30)
    reason: Cannot | None = None


class Done(BaseModel):
    """One turn that is over, as it is stored: with a result, or with an error in our own words."""

    model_config = ConfigDict(extra="forbid")

    tool: Tool | None = None  # null: no known tool, or no usable answer
    params: dict[str, Any] = {}
    result: Result | None = None
    error: str | None = None


class Ending(BaseModel):
    state: Literal["answered", "asked_back", "cannot"]
    checked: Checked = Checked()
    asked_back: AskedBack | None = None
    cannot: Cannot | None = None


@dataclass(frozen=True)
class Asked:
    """What the AI learns about the question. No name and no id of the person."""

    question: str
    role: Role
    earlier: Sequence[tuple[str, str]] = ()  # questions of this conversation, with what was shown


@dataclass
class Agent[Call]:
    ai: Ai
    ledger: Ledger[Call]
    tools: Toolbox  # with no results yet: they come from `done`
    asked: Asked
    done: list[Done] = field(default_factory=list)  # of an earlier attempt
    save: Callable[[Done], None] = lambda done: None  # before the next call
    prompt: str = PROMPT
    seconds: Callable[[], float] = time.monotonic  # since any moment

    def __post_init__(self) -> None:
        self.tools.results = [done.result for done in self.done if done.result]

    def run(self) -> tuple[Ending, Turn]:
        """Raises Unusable, TookTooLong, and what the ledger and the call raise."""
        started = self.seconds()
        while True:
            passed = self.seconds() - started
            if passed >= MAX_SECONDS:
                raise TookTooLong
            is_last = self._is_last(passed)
            if len(self.done) >= MAX_CALLS:
                raise Unusable
            turn = self._ask(is_last)
            if turn is None or (is_last and turn.next is Kind.USE_TOOL):
                if is_last or any(each.tool is None and each.error == _BAD for each in self.done):
                    raise Unusable
                self._add(Done(error=_BAD))
            elif turn.next is Kind.USE_TOOL:
                self._add(self._use(turn))
            else:
                return self._ending(turn), turn

    def _is_last(self, passed: float) -> bool:
        errors = sum(each.error is not None for each in self.done)
        return (
            len(self.done) >= MAX_CALLS - 1
            or len(self.tools.results) >= MAX_TOOL_RUNS
            or errors > MAX_ERRORS
            or passed >= LAST_CALL_AFTER
        )

    def _add(self, done: Done) -> None:
        self.save(done)
        self.done.append(done)

    # ---- One call ----

    def _ask(self, is_last: bool) -> Turn | None:
        provider = self.ai.provider
        assert provider is not None  # noqa: S101 - the caller checks; narrows the type for mypy
        request = self.request(is_last)
        call = self.ledger.reserve(request, worst_cost(request))
        result = call_external(
            "llm",
            PURPOSE,
            lambda: provider.generate_structured(request),
            finish=lambda outcome: self.ledger.finish(call, request, outcome),
            unavailable=UNAVAILABLE,
            fault=self.ai.fault,
            bad_output=lambda: LLMResult('{"planned": "fault"', "end_turn", 0, 0),
        )
        return parse_turn(result.text) if result.stop_reason == "end_turn" else None

    def request(self, is_last: bool) -> LLMRequest:
        """The fixed text first and the newest result last, so that the provider can use its start
        again."""
        assert self.ai.model is not None  # noqa: S101 - as in _ask
        steps = [_step_text(n, done) for n, done in enumerate(self.done, 1)]
        return LLMRequest(
            model=self.ai.model,
            effort=self.ai.effort,
            system=_prompt(self.prompt),
            content=[
                Text("\n\n".join([question_text(self.asked), *steps])),
                Text(_LAST if is_last else _NEXT),
            ],
            schema=schema(with_tools=not is_last, prompt=self.prompt),
            max_tokens=MAX_TOKENS,
        )

    # ---- One tool ----

    def _use(self, turn: Turn) -> Done:
        try:
            tool = Tool(turn.tool or "")
        except ValueError:
            return Done(error="There is no such tool.")
        # The form has one list of parameters for all tools. Empty means: not given.
        given = {k: v for k, v in (turn.params or {}).items() if v not in (None, "", [])}
        if any(each.tool is tool and each.params == given and each.result for each in self.done):
            return Done(tool=tool, params=given, error="This was done already. Use its result.")
        try:
            parse_params(tool, given)
        except NotPossible as exc:
            # What doesn't fit isn't kept: it can be anything.
            return Done(tool=tool, error=str(exc))
        try:
            result = self.tools.run(tool, given)
        except NotPossible as exc:
            return Done(tool=tool, params=given, error=str(exc))
        except DBAPIError as exc:
            if getattr(exc.orig, "sqlstate", None) != _QUERY_CANCELED:
                raise
            return Done(tool=tool, params=given, error="This took too long. Ask for less.")
        return Done(tool=tool, params=given, result=result)

    # ---- The end ----

    def _ending(self, turn: Turn) -> Ending:
        results, named = self.tools.results, names_asked_for(self.done)
        if turn.next is Kind.ANSWER:
            return Ending(state="answered", checked=check(turn.sentences or [], results, named))
        if turn.next is Kind.ASK_BACK:
            asked = check_question(turn.question or "", turn.choices or [], results, named)
            return Ending(state="asked_back", asked_back=asked)
        return Ending(state="cannot", cannot=turn.reason or Cannot.NO_TOOL_FOR_THIS)


def names_asked_for(steps: Sequence[Done]) -> list[str]:
    """Vendors and numbers that the AI looked for. Also if there are none, they are names."""
    keys = ("vendor", "name", "order_number", "invoice")
    given = [str(each.params[key]) for each in steps for key in keys if key in each.params]
    return [name for name in given if not (name[:1] == "I" and name[1:].isdecimal())]


def parse_turn(text: str) -> Turn | None:
    """Null if it breaks the form."""
    try:
        turn = Turn.model_validate(json.loads(text))
    except (ValidationError, ValueError, RecursionError):
        return None
    needs: Mapping[Kind, object] = {
        Kind.USE_TOOL: turn.tool, Kind.ANSWER: turn.sentences, Kind.ASK_BACK: turn.question,
        Kind.CANNOT: turn.reason,
    }  # fmt: skip
    return turn if needs[turn.next] else None


# ---- What the AI reads ----

_BAD = "Your answer didn't fit the form."
_NEXT = "Give your next step in the form."
_LAST = (
    "This is the last step, and no tool can be used any more. Answer with what the evidence says,"
    " ask back, or say that you can't."
)
_FOR_ME = {
    Role.CLERK: Acts.AP_EXECUTIVE, Role.MANAGER: Acts.FINANCE_MANAGER,
}  # fmt: skip


@lru_cache
def _prompt(name: str) -> str:
    return (files("mizan") / "prompts" / "ask" / f"{name}.md").read_text("utf-8")


def prompt_version(name: str = PROMPT) -> str:
    """The file's name and the start of its hash, so an edited file can't pass as the old one."""
    return f"ask/{name}-{hashlib.sha256(_prompt(name).encode()).hexdigest()[:8]}"


def question_text(asked: Asked) -> str:
    acts = _FOR_ME.get(asked.role)
    for_me = f"`acts` = `{acts}`" if acts else "nothing: no invoice ever waits for an Admin"
    lines = [f"The person is {_a(ROLE_NAMES[asked.role])}. “Waiting for me” means {for_me}."]
    for question, answer in asked.earlier[-MAX_EARLIER:]:
        lines.append(f"<earlier>\nQuestion: {safe(question)}\nShown: {safe(answer)}\n</earlier>")
    lines.append(f"<question>\n{safe(asked.question)}\n</question>")
    return "\n\n".join(lines)


def _a(name: str) -> str:
    return f"{'an' if name[0] in 'AEIOU' else 'a'} {name}"


def _step_text(n: int, done: Done) -> str:
    given = safe(json.dumps(done.params, ensure_ascii=False))
    lines = [f"Step {n}: {done.tool} {given}" if done.tool else f"Step {n}"]
    if done.error:
        lines.append(f"Not possible: {safe(done.error)}")
    if done.result:
        lines += [f"Result: {safe(done.result.found)}"]
        lines += [f"Note: {safe(done.result.note)}"] if done.result.note else []
        lines += [block_text(block) for block in done.result.blocks]
    return "\n".join(lines)


def block_text(block: Block) -> str:
    """Only our own ids stand in the tag. Everything from a document is inside, and can't close
    it."""
    lines = [
        f"{{{block.id}{'.' + key if key else ''}}} = {safe(place.words)}"
        for key, place in block.places.items()
    ]
    lines += [f"Note: {safe(note)}" for note in block.notes]
    lines += [f"Text: {safe(block.text)}"] if block.text else []
    return "\n".join([f'<evidence id="{block.id}">', *lines, "</evidence>"])


# ---- The form ----


def _one_of(values: type[StrEnum]) -> dict[str, Any]:
    return {"type": "string", "enum": [value.value for value in values]}


def schema(*, with_tools: bool, prompt: str = PROMPT) -> dict[str, Any]:
    """Written out, so that both providers accept it. The parameters of all tools are in one list,
    and `tools.parse_params` checks which ones belong to the tool. v1 keeps the form that it was
    measured with."""
    text, yes = {"type": "string"}, {"type": "boolean"}
    texts = {"type": "array", "items": text}
    sentence = {
        "type": "object",
        "properties": {"text": text, "ids": texts},
        "required": ["text", "ids"],
        "additionalProperties": False,
    }
    properties: dict[str, Any] = {
        "next": {
            "type": "string",
            "enum": [kind.value for kind in Kind if with_tools or kind is not Kind.USE_TOOL],
        },
    }
    if with_tools:
        params: dict[str, Any] = {
            "vendor": text, "order_number": text, "acts": _one_of(Acts), "step": _one_of(Step),
            "problems": {"type": "array", "items": _one_of(StoppedBy)}, "period": _one_of(Period),
            "date_of": _one_of(DateOf), "sort": _one_of(NewestOrOldest),
            "measure": _one_of(Measure), "group_by": _one_of(GroupBy),
            "compare_with_before": yes, "invoice": text, "question": text, "name": text,
            "unconfirmed_only": yes, "without_address_only": yes, "kind": _one_of(ActionKind),
            "topic": _one_of(Topic),
        }  # fmt: skip
        if prompt != "v1":
            params = {name: params[name] for name in ORDER}
        properties |= {
            "tool": _one_of(Tool),
            "params": {"type": "object", "properties": params, "additionalProperties": False},
        }
    properties |= {
        "sentences": {"type": "array", "items": sentence},
        "question": text,
        "choices": {**texts, "description": f"At most {MAX_CHOICES}"},
        "reason": _one_of(Cannot),
    }
    return {
        "type": "object",
        "properties": properties,
        "required": ["next"],
        "additionalProperties": False,
    }
