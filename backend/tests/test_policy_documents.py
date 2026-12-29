"""The five policy documents (eval/datasets/policies) and the questions about them.

The search of Day 7 will quote these documents, so what they say must agree with the code.
"""

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from generators.policies import build_policies

from mizan.policy_config import DEFAULT_POLICY
from tests.test_dataset import REPO, open_pdf, page_texts

POLICIES = REPO / "eval" / "datasets" / "policies"
LABEL = "Synthetic demo document"
ACTIVE_POLICY, OLD_POLICY = "policy-v2.pdf", "policy-v1.pdf"
HEADING = re.compile(r"\d+\. \S")

# Where the active policy prints each limit. The key is the one in DEFAULT_POLICY.
PRINTED_LIMITS = {
    "price_pct": r"no more than ([\d.]+)% of the purchase order price",
    "price_abs": r"no more than ₹([\d.]+) per unit",
    "qty_tol": r"quantity limit is ([\d.]+) units",
    "line_abs": r"line amount may differ by up to ₹([\d.]+)",
    "total_abs": r"totals may differ by up to ₹([\d.]+)",
    "dup_amount_pct": r"amounts are within ([\d.]+)% of each other",
    "dup_days": r"dates are within ([\d.]+) days of each other",
}
ANY_LIMIT = re.compile(r"₹\s?\d|\d\s?%|\d (?:days?|units?)\b")


def read_json(name: str) -> Any:
    return json.loads((POLICIES / name).read_text("utf-8"))


def documents() -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = read_json("manifest.json")["documents"]
    return listed


def questions() -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = read_json("questions.json")["questions"]
    return listed


def whole_text(name: str) -> str:
    return " ".join(page_texts(POLICIES / name))


def sections(name: str) -> dict[tuple[int, str], str]:
    """(page, heading) -> text below it. Headings are the numbered lines in larger bold text."""
    found: dict[tuple[int, str], str] = {}
    with open_pdf(POLICIES / name) as pdf:
        for number, page in enumerate(pdf, 1):
            current = None  # a section never continues on the next page
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = " ".join("".join(span["text"] for span in line["spans"]).split())
                    first = line["spans"][0]
                    large = "Bold" in first["font"] and first["size"] >= 12
                    if large and HEADING.match(text):
                        current = (number, text)
                        found[current] = ""
                    elif current and first["size"] > 8:  # not the line at the foot of the page
                        found[current] = f"{found[current]} {text}".strip()
    return found


# ---- Files ----


def test_building_twice_gives_identical_files(tmp_path: Path) -> None:
    built = []
    for folder in (tmp_path / "one", tmp_path / "two"):
        build_policies(folder)
        built.append({path.name: path.read_bytes() for path in folder.iterdir()})
    assert built[0] == built[1]
    assert set(built[0]) == {"manifest.json", *(d["file"] for d in documents())}
    listed = json.loads(built[0]["manifest.json"])["documents"]
    for document in listed:
        assert document["sha256"] == hashlib.sha256(built[0][document["file"]]).hexdigest()


def test_committed_files_match_the_manifest_and_the_generator(tmp_path: Path) -> None:
    for document in documents():
        content = (POLICIES / document["file"]).read_bytes()
        assert document["sha256"] == hashlib.sha256(content).hexdigest()
    on_disk = {path.name for path in POLICIES.iterdir()}
    assert on_disk == {"manifest.json", "questions.json", *(d["file"] for d in documents())}

    build_policies(tmp_path)
    rebuilt = json.loads((tmp_path / "manifest.json").read_text("utf-8"))["documents"]
    for old, new in zip(documents(), rebuilt, strict=True):
        # Raw PDF bytes may differ between systems, so across systems the text is compared.
        assert old | {"sha256": ""} == new | {"sha256": ""}
        assert page_texts(tmp_path / new["file"]) == page_texts(POLICIES / old["file"])


def test_every_page_has_the_label_and_a_text_layer() -> None:
    assert len(documents()) == 5
    for document in documents():
        pages = page_texts(POLICIES / document["file"])
        assert 1 <= len(pages) <= 3, document["file"]
        for page in pages:
            assert LABEL in page, document["file"]
            assert len(page) > 300, document["file"]


def test_headings_are_numbered_without_gaps() -> None:
    for document in documents():
        found = sections(document["file"])
        numbers = [int(heading.split(".")[0]) for _, heading in found]
        assert numbers == list(range(1, len(numbers) + 1)), document["file"]
        assert all(len(text) > 40 for text in found.values()), document["file"]


# ---- Versions and vendors ----


def test_exactly_one_version_of_the_policy_is_active() -> None:
    versions = [d for d in documents() if d["kind"] == "matching_policy"]
    active = [d for d in versions if d["is_active"]]
    replaced = [d for d in versions if not d["is_active"]]
    assert [(d["file"], d["version"]) for d in active] == [(ACTIVE_POLICY, 2)]
    assert [(d["file"], d["version"]) for d in replaced] == [(OLD_POLICY, 1)]
    assert active[0]["effective_to"] is None
    assert replaced[0]["effective_to"] < active[0]["effective_from"]
    assert all("Replaced by version 2" in page for page in page_texts(POLICIES / OLD_POLICY))
    assert "Replaced by" not in whole_text(ACTIVE_POLICY)


def test_both_versions_have_the_same_sections() -> None:
    old, new = ([h for _, h in sections(name)] for name in (OLD_POLICY, ACTIVE_POLICY))
    assert old == new


def test_only_the_agreement_belongs_to_a_vendor_and_it_is_a_dev_vendor() -> None:
    with_vendor = [d for d in documents() if d["vendor"]]
    assert [d["kind"] for d in with_vendor] == ["vendor_agreement"]
    vendor = with_vendor[0]["vendor"]
    cases = json.loads((REPO / "eval/datasets/ap_cases/manifest.json").read_text("utf-8"))
    assert vendor in {c["vendor"] for c in cases["cases"] if c["split"] == "dev"}
    name = next(v["name"] for v in cases["vendors"] if v["id"] == vendor)
    assert name in whole_text(with_vendor[0]["file"])


# ---- What the active policy says ----


@pytest.mark.parametrize("key", DEFAULT_POLICY)
def test_each_printed_limit_is_the_default_in_the_code(key: str) -> None:
    printed = re.findall(PRINTED_LIMITS[key], whole_text(ACTIVE_POLICY))
    assert [Decimal(value) for value in printed] == [Decimal(DEFAULT_POLICY[key])]


def test_the_active_policy_prints_no_other_limit() -> None:
    """A number that no pattern above checks could become wrong without a failing test."""
    assert len(ANY_LIMIT.findall(whole_text(ACTIVE_POLICY))) == len(PRINTED_LIMITS)


def test_the_active_policy_says_which_limits_are_in_force() -> None:
    sentence = "The limits set in Mizan are the ones in force. This document explains them."
    assert sentence in whole_text(ACTIVE_POLICY)


def test_the_active_policy_says_which_invoices_it_covers() -> None:
    sentence = (
        "This version applies to every invoice checked from 1 April 2026, whatever the date "
        "printed on the invoice."
    )
    first = sections(ACTIVE_POLICY)[1, "1. Purpose and scope"]
    assert sentence in first


def test_the_words_of_rag_02_are_not_used() -> None:
    """The search must find this rule by its meaning, so the usual name appears nowhere."""
    for document in documents():
        assert not re.search(r"short[\s-]*ship", whole_text(document["file"]), re.I)
    rule = "quantity received is less than the quantity ordered or billed"
    assert rule in whole_text(ACTIVE_POLICY)


# ---- The questions ----


def test_the_questions_have_the_planned_mix() -> None:
    asked = questions()
    assert len({q["id"] for q in asked}) == len({q["question"] for q in asked}) == 27
    assert Counter(q["split"] for q in asked) == {"dev": 20, "eval": 7}
    kinds = {"exact_words", "same_meaning", "old_rule", "one_vendor", "no_answer"}
    for split in ("dev", "eval"):
        assert {q["kind"] for q in asked if q["split"] == split} == kinds
    assert [q["kind"] for q in asked].count("no_answer") == 5


@pytest.mark.parametrize("question", questions(), ids=lambda q: q["id"])
def test_each_answer_is_in_the_named_section_on_the_named_page(question: dict[str, Any]) -> None:
    place = [question[name] for name in ("document", "page", "section", "answer")]
    if question["kind"] == "no_answer":
        assert place == [None] * 4
        return
    document = next(d for d in documents() if d["file"] == question["document"])
    asked_for = question.get("invoice_date", "2026-12-15")
    assert document["effective_from"] <= asked_for <= (document["effective_to"] or asked_for)
    assert document["vendor"] == question["vendor"]
    text = sections(document["file"])[question["page"], question["section"]]
    assert question["answer"] in text


def test_an_old_rule_question_has_another_answer_in_the_old_version() -> None:
    old = {heading: text for (_, heading), text in sections(OLD_POLICY).items()}
    asked = [q for q in questions() if q["kind"] == "old_rule"]
    assert len(asked) >= 3
    for question in asked:
        if question["document"] == OLD_POLICY:  # an invoice from when the old rule was valid
            continue
        assert question["document"] == ACTIVE_POLICY
        assert question["old_answer"] in old[question["section"]]
        assert question["old_answer"] not in whole_text(ACTIVE_POLICY)
        assert question["answer"] not in old[question["section"]]
