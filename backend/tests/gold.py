"""Answers as a perfect AI would give them, made from the gold files of D01 to D20."""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from mizan import pdf
from mizan.config import REPO_ROOT
from mizan.extraction.answer import CHARGE_CELLS
from mizan.extraction.evidence import Page
from mizan.extraction.fields import SPECS
from mizan.pdf import PageText
from tests import extra_cases

assert REPO_ROOT is not None
CASES = REPO_ROOT / "eval" / "datasets" / "ap_cases"
PRACTICE = REPO_ROOT / "eval" / "datasets" / "practice"
DEV_FILES = [
    f"D{n:02}/{gold.name.removesuffix('.gold.json')}"
    for n in range(1, 21)
    for gold in sorted((CASES / f"D{n:02}").glob("*.gold.json"))
]

# H01 to H04. H05 and H06 are the exam (generators/cases_practice.py).
PRACTICE_FILES = [f"H{n:02}/{name}" for n in range(1, 5) for name in ("grn-1", "invoice", "po")]
SUMS_FILES = [f"H07/{name}" for name in ("grn-1", "invoice", "po")]  # only for LINE_ARITHMETIC
EXAM_FILES = [f"H{n:02}/{name}" for n in (5, 6) for name in ("grn-1", "invoice", "po")]


def _folder(name: str) -> Path:
    if name.startswith("H"):
        return PRACTICE
    return extra_cases.folder() if name.startswith("X") else CASES


def gold(name: str) -> dict[str, Any]:
    result: dict[str, Any] = json.loads((_folder(name) / f"{name}.gold.json").read_text("utf-8"))
    return result


def pdf_bytes(name: str) -> bytes:
    return (_folder(name) / f"{name}.pdf").read_bytes()


@lru_cache
def page_texts(name: str) -> list[PageText]:
    return pdf.read_pages(pdf_bytes(name))


def pages(name: str) -> list[Page]:
    return [Page(page.text, page.words) for page in page_texts(name)]


def _row(row: dict[str, Any], cells: list[str]) -> dict[str, Any]:
    raw = {name: row[name]["raw_text"] or "" for name in cells}
    return {
        **raw,
        "page": next(row[name]["page"] for name in cells if raw[name]),
        "evidence": " ".join(text for text in raw.values() if text),
        "illegible": [],
    }


def perfect_answer(name: str) -> dict[str, Any]:
    truth = gold(name)
    spec = SPECS[truth["doc_type"]]
    answer: dict[str, Any] = {"detected_type": truth["doc_type"]}
    for field in spec.header:
        raw = truth[field]["raw_text"] or ""
        answer[field] = {
            "raw_text": raw,
            "page": truth[field]["page"] or 0,
            "evidence": raw,
            "null_reason": "none" if raw else "not_present",
        }
    answer["lines"] = [_row(row, list(spec.line)) for row in truth["lines"]]
    if spec.has_charges:
        charges = truth.get("extra_charges", [])
        answer["extra_charges"] = [_row(row, list(CHARGE_CELLS)) for row in charges]
    return answer
