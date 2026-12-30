"""The form that the AI fills in."""

import json
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class Action(StrEnum):
    """What a person could do next. No code decides about the invoice, and there must never be one:
    not approve, clear, reject, hold or pay. The words for each are ours (frontend/src/words.ts)."""

    ASK_SUPPLIER_CORRECTED_INVOICE = "ask_supplier_corrected_invoice"
    ASK_SUPPLIER_CREDIT_NOTE = "ask_supplier_credit_note"
    ASK_SUPPLIER_TO_EXPLAIN = "ask_supplier_to_explain"
    WAIT_FOR_RECEIPT = "wait_for_receipt"
    ASK_WAREHOUSE = "ask_warehouse"
    ASK_PROCUREMENT = "ask_procurement"
    ASK_FINANCE_MANAGER = "ask_finance_manager"
    CHECK_VALUE_ON_DOCUMENT = "check_value_on_document"
    CONFIRM_VENDOR = "confirm_vendor"


class _Form(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Claim(_Form):
    text: str = Field(min_length=1, max_length=600)
    ids: list[str] = Field(max_length=12)


class Answer(_Form):
    facts: list[Claim] = Field(max_length=12)
    interpretation: list[Claim] = Field(max_length=6)
    unknowns: list[str] = Field(max_length=8)
    conflicts: list[Claim] = Field(max_length=6)
    actions: list[Action] = Field(max_length=5)


class BadAnswer(Exception):
    """It doesn't fit the form. The problems never quote the answer."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("bad answer")
        self.problems = problems


def parse_answer(text: str) -> Answer:
    try:
        return Answer.model_validate(json.loads(text))
    except ValidationError as exc:
        raise BadAnswer(
            [
                f"{'.'.join(map(str, e['loc'])) or 'the answer'}: {e['type']}"
                for e in exc.errors(include_input=False, include_context=False, include_url=False)
            ][:10]
        ) from None
    except (ValueError, RecursionError):
        raise BadAnswer(["the answer isn't valid JSON"]) from None


def _claims(what: str) -> dict[str, Any]:
    claim = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
            "ids": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["text", "ids"],
        "additionalProperties": False,
    }
    return {"type": "array", "description": what, "items": claim}


def schema() -> dict[str, Any]:
    """Written out, so that both providers accept it. `parse_answer` checks the limits."""
    properties: dict[str, Any] = {
        "facts": _claims("What the evidence says. Each with the ids it comes from."),
        "interpretation": _claims("What it may mean."),
        "unknowns": {"type": "array", "items": {"type": "string"}},
        "conflicts": _claims("Where two pieces of evidence disagree."),
        "actions": {
            "type": "array",
            "items": {"type": "string", "enum": [action.value for action in Action]},
        },
    }
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }
