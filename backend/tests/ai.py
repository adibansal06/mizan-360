"""A stand-in for the AI provider, for tests."""

import json
from collections.abc import Callable
from typing import Any

from mizan.ai import Ai
from mizan.external import CallFailed
from mizan.llm import LLMRequest, LLMResult
from tests.gold import perfect_answer

MODEL = "claude-haiku-5-5"

Step = LLMResult | Exception | Callable[[LLMRequest], LLMResult]


def answered(answer: object, stop_reason: str = "end_turn") -> LLMResult:
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return LLMResult(text=text, stop_reason=stop_reason, input_tokens=5000, output_tokens=1000)


def perfect(name: str) -> LLMResult:
    return answered(perfect_answer(name))


def down(kind: str = "server_error", *, billed: bool = False) -> CallFailed:
    return CallFailed(kind, billed=billed)


class ScriptedProvider:
    """Gives these answers in turn, then fails the test."""

    name = "anthropic"

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.requests: list[LLMRequest] = []

    def generate_structured(self, request: LLMRequest) -> LLMResult:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step if isinstance(step, LLMResult) else step(request)


def make_ai(*steps: Step, **changes: Any) -> tuple[Ai, ScriptedProvider]:
    provider = ScriptedProvider(*steps)
    return Ai(**{"provider": provider, "model": MODEL, **changes}), provider
