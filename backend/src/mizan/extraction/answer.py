"""The shape of the AI's answer. The provider is asked to enforce it; we check it again anyway.

Every property is required and none can be null, because the provider limits how many may be. So
"not printed" is an empty text, with a reason.
"""

import json
from collections.abc import Mapping
from functools import lru_cache
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    create_model,
)

from mizan.extraction.fields import SPECS

DETECTED_TYPES = ("invoice", "purchase_order", "goods_receipt", "credit_note", "other")
NULL_REASONS = ("none", "not_present", "illegible")
MAX_ROWS = 1000


class BadAnswer(Exception):
    """The answer can't be used. `problems` name places in it, never what it says."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("; ".join(problems))
        self.problems = problems


def _storable(text: str) -> str:
    if "\x00" in text:
        raise ValueError("control character")
    text.encode()  # half a surrogate pair raises UnicodeEncodeError, which is a ValueError
    return text


def _lower(value: object) -> object:
    return value.lower() if isinstance(value, str) else value


_Text = Annotated[str, Field(max_length=2000), AfterValidator(_storable)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class ValueAnswer(_Strict):
    raw_text: _Text
    page: int
    evidence: _Text
    null_reason: Annotated[Literal["none", "not_present", "illegible"], BeforeValidator(_lower)]


class RowAnswer(_Strict):
    cells: dict[str, str]
    page: int
    evidence: str
    illegible: list[str]


class Answer(BaseModel):
    detected_type: str
    header: dict[str, ValueAnswer]
    lines: list[RowAnswer]
    charges: list[RowAnswer]


CHARGE_CELLS = ("description", "amount")


def _object(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(properties),
        "additionalProperties": False,
    }


def _row_schema(cells: tuple[str, ...]) -> dict[str, Any]:
    text = {"type": "string"}
    return _object(
        {
            "page": {"type": "integer"},
            **dict.fromkeys(cells, text),
            "evidence": text,
            "illegible": {"type": "array", "items": {"type": "string", "enum": list(cells)}},
        }
    )


@lru_cache
def _schema_json(doc_type: str) -> str:
    spec = SPECS[doc_type]
    text = {"type": "string"}
    value = _object(
        {
            "raw_text": text,
            "page": {"type": "integer"},
            "evidence": text,
            "null_reason": {"type": "string", "enum": list(NULL_REASONS)},
        }
    )
    properties: dict[str, Any] = {
        "detected_type": {"type": "string", "enum": list(DETECTED_TYPES)},
        **{name: {"$ref": "#/$defs/value"} for name in spec.header},
        "lines": {"type": "array", "items": _row_schema(tuple(spec.line))},
    }
    if spec.has_charges:
        properties["extra_charges"] = {"type": "array", "items": _row_schema(CHARGE_CELLS)}
    return json.dumps({**_object(properties), "$defs": {"value": value}})


def schema(doc_type: str) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(_schema_json(doc_type))
    return result


def _row_model(name: str, cells: tuple[str, ...]) -> type[BaseModel]:
    fields: dict[str, Any] = {cell: (_Text, ...) for cell in cells}
    illegible = list[Annotated[Literal[cells], BeforeValidator(_lower)]]  # type: ignore[valid-type]
    return create_model(
        name, __base__=_Strict, page=(int, ...), evidence=(_Text, ...), illegible=(illegible, ...),
        **fields,
    )  # fmt: skip


@lru_cache
def _model(doc_type: str) -> type[BaseModel]:
    spec = SPECS[doc_type]
    detected = Annotated[Literal[DETECTED_TYPES], BeforeValidator(_lower)]  # type: ignore[valid-type]
    fields: dict[str, Any] = {name: (ValueAnswer, ...) for name in spec.header}
    rows = Field(max_length=MAX_ROWS)
    fields["lines"] = (list[_row_model("Line", tuple(spec.line))], rows)  # type: ignore[misc]
    if spec.has_charges:
        fields["extra_charges"] = (list[_row_model("Charge", CHARGE_CELLS)], rows)  # type: ignore[misc]
    return create_model("Answer", __base__=_Strict, detected_type=(detected, ...), **fields)


def _row(row: dict[str, Any]) -> RowAnswer:
    page, evidence, illegible = (row.pop(key) for key in ("page", "evidence", "illegible"))
    return RowAnswer(cells=row, page=page, evidence=evidence, illegible=illegible)


def parse_answer(text: str, doc_type: str) -> Answer:
    """The whole answer, or BadAnswer. Never a part of it."""
    try:
        found = _model(doc_type).model_validate_json(text).model_dump()
    except ValidationError as exc:
        errors = exc.errors(include_input=False, include_context=False, include_url=False)
        raise BadAnswer(
            [f"{'.'.join(map(str, e['loc'])) or 'answer'}: {e['type']}" for e in errors[:20]]
        ) from None
    return Answer(
        detected_type=found.pop("detected_type"),
        lines=[_row(row) for row in found.pop("lines")],
        charges=[_row(row) for row in found.pop("extra_charges", [])],
        header=found,
    )
