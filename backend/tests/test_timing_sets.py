"""The two timing sets (eval/datasets/timing), for the before/after measurement.

The project owner is the person being timed. So a failure here names no folder and no problem: every
check runs through quietly(), and nobody should add a message, an ID or a parameter that tells more.
The five checks per case are those of docs/PRODUCT_REQUIREMENTS.md section 4.
"""

import json
import re
import tempfile
from collections import Counter
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from functools import cache
from itertools import combinations
from pathlib import Path
from typing import Any

import pytest
from generators.build import build_timing
from generators.templates import INVOICE_LAYOUTS

from tests.test_dataset import (
    CASES,
    MANIFEST,
    NUMERIC_DATE,
    REPO,
    Problem,
    all_invoices,
    fields_of,
    gold,
    number,
    of_type,
    open_pdf,
    page_texts,
    pdf_names,
    problems,
    supplier,
    surely_apart,
)

TIMING = REPO / "eval" / "datasets" / "timing"
FOLDERS = [f"set-{name}/{n}" for name in "ab" for n in range(1, 6)]
MESSAGE = "a timing case is wrong: see eval/datasets/timing/answers.json"
REQUESTS = {"revised invoice", "credit note", "clarification", "no email needed"}
LISTED_ORDER = [
    "price_variance",
    "quantity_over_received",
    "missing_receipt",
    "duplicate",
    "total_error",
]
Documents = dict[str, dict[str, Any]]


def quietly(check: Callable[[], None]) -> None:
    """Run a check. If it fails, say only that it did: no values, no folder, no traceback."""
    failed = False
    try:
        check()
    except Exception:
        failed = True
    if failed:
        pytest.fail(MESSAGE, pytrace=False)


@cache
def regenerated() -> tuple[Path, dict[str, Documents]]:
    """A fresh copy of the documents, and what is printed on them."""
    root = Path(tempfile.mkdtemp())
    return root, build_timing(root)


def answers() -> dict[str, Any]:
    content: dict[str, Any] = json.loads((TIMING / "answers.json").read_text("utf-8"))
    return content


def under_test(documents: Documents) -> str:
    return max(name for name in documents if name.startswith("invoice"))


def what_is_wrong(folder: str, name: str, with_the_others: bool) -> set[Problem]:
    printed = regenerated()[1]
    later = {n for n in printed[folder] if n.startswith("invoice") and n > name}
    own = [d for n, d in printed[folder].items() if n != name and n not in later]
    if with_the_others:
        own += [gold(case, n) for case in CASES for n in pdf_names(case)]
        own += [d for other in FOLDERS if other != folder for d in printed[other].values()]
    found, flags = problems(
        printed[folder][name],
        " ".join(page_texts(TIMING / folder / name)),
        "not_marked",
        of_type(own, "purchase_order"),
        of_type(own, "goods_receipt"),
        of_type(own, "invoice"),
    )
    assert not flags
    return found


def test_a_failure_reveals_nothing() -> None:
    def check() -> None:
        raise ValueError("the answer")

    with pytest.raises(pytest.fail.Exception) as failure:
        quietly(check)
    assert str(failure.value) == MESSAGE
    assert failure.value.__context__ is None


def test_folders_hold_only_pdfs_with_neutral_names() -> None:
    def check() -> None:
        files = {p.relative_to(TIMING).as_posix() for p in TIMING.rglob("*") if p.is_file()}
        assert "answers.json" in files
        for file in files - {"answers.json"}:
            assert re.fullmatch(r"set-[ab]/[1-5]/(po|invoice(-[12])?|grn-1)\.pdf", file)
        assert {file.rsplit("/", 1)[0] for file in files if "/" in file} == set(FOLDERS)

    quietly(check)


def test_committed_documents_are_what_the_generator_writes() -> None:
    def check() -> None:
        root, printed = regenerated()
        for folder in FOLDERS:
            assert {p.name for p in (TIMING / folder).iterdir()} == set(printed[folder])
            for name, document in printed[folder].items():
                pages = page_texts(TIMING / folder / name)
                assert pages == page_texts(root / folder / name)
                for field in fields_of(document):
                    if field["raw_text"] is not None:
                        assert field["raw_text"] in pages[field["page"] - 1]
                with open_pdf(TIMING / folder / name) as pdf:
                    metadata = pdf.metadata or {}
                    fonts = {font[3] for page in pdf for font in page.get_fonts()}
                assert metadata["title"] == document["document_number"]["value"]
                assert not metadata["subject"] and not metadata["keywords"]
                assert all("DejaVuSans" in font for font in fonts)

    quietly(check)


def amounts_on_paper(kind: str, line: int | None, documents: Documents) -> dict[str, Any]:
    """The numbers that a correct answer names, read from the documents."""
    invoice, order = documents[under_test(documents)], documents["po.pdf"]
    receipts = of_type(list(documents.values()), "goods_receipt")

    def accepted(code: str) -> Decimal:
        rows = [row for receipt in receipts for row in receipt["lines"]]
        return sum(
            (number(r["accepted_qty"]) for r in rows if r["item_code"]["value"] == code),
            Decimal(0),
        )

    if kind == "missing_receipt":
        return {
            "invoiced_quantities": [number(x["qty"]) for x in invoice["lines"]],
            "accepted_quantities": [accepted(x["item_code"]["value"]) for x in invoice["lines"]],
        }
    if kind == "duplicate":
        return {"invoice_total": number(invoice["grand_total"])}
    if kind == "total_error":
        taxes = [invoice[head] for head in ("cgst", "sgst", "igst") if invoice[head]["value"]]
        right = number(invoice["subtotal"]) + sum(number(tax) for tax in taxes)
        printed = number(invoice["grand_total"])
        return {"printed_total": printed, "correct_total": right, "difference": printed - right}
    assert line is not None
    billed = invoice["lines"][line - 1]
    code, qty = billed["item_code"]["value"], number(billed["qty"])
    ordered = next(x for x in order["lines"] if x["item_code"]["value"] == code)
    if kind == "price_variance":
        gap = number(billed["unit_price"]) - number(ordered["unit_price"])
        return {
            "ordered_unit_price": number(ordered["unit_price"]),
            "invoiced_unit_price": number(billed["unit_price"]),
            "difference_per_unit": gap,
            "invoiced_quantity": qty,
            "difference_before_gst": gap * qty,
        }
    excess = qty - accepted(code)
    return {
        "invoiced_quantity": qty,
        "accepted_quantity": accepted(code),
        "excess_quantity": excess,
        "unit_price": number(billed["unit_price"]),
        "excess_before_gst": excess * number(billed["unit_price"]),
    }


def expected_problems(answer: dict[str, Any], lines: int) -> set[Problem]:
    kind, line = answer["discrepancy"]["type"], answer["discrepancy"]["line"]
    amounts = answer["amounts_and_quantities"]
    if kind == "price_variance":
        gap = Decimal(amounts["difference_per_unit"])
        return {("MISMATCH", "PRICE_VARIANCE", line, gap)}
    if kind == "quantity_over_received":
        gap = Decimal(amounts["excess_quantity"])
        return {("MISMATCH", "QTY_VS_RECEIVED", line, gap)}
    if kind == "missing_receipt":
        return {("INCOMPLETE", "awaiting_receipt", n, None) for n in range(1, lines + 1)}
    if kind == "duplicate":
        return {("HOLD", "DUPLICATE_HARD", None, None)}
    assert kind == "total_error"
    return {("MISMATCH", "TOTALS", None, Decimal(amounts["difference"]))}


@pytest.mark.parametrize("loaded", ["alone", "with all 80 case sets"])
def test_each_case_has_exactly_its_stated_problem(loaded: str) -> None:
    def check() -> None:
        printed, stated = regenerated()[1], answers()
        for folder in FOLDERS:
            documents = printed[folder]
            name = under_test(documents)
            together = loaded != "alone"
            expected = expected_problems(stated[folder], len(documents[name]["lines"]))
            assert what_is_wrong(folder, name, together) == expected
            if name != "invoice.pdf":  # the earlier invoice has no problem of its own
                assert what_is_wrong(folder, "invoice-1.pdf", together) == set()

    quietly(check)


def test_answers_agree_with_the_documents() -> None:
    def decimals(value: Any) -> Any:
        if isinstance(value, list):
            return [decimals(item) for item in value]
        assert isinstance(value, str)  # never a JSON number
        return Decimal(value)

    def check() -> None:
        printed, stated = regenerated()[1], answers()
        assert set(stated) - {"about"} == set(FOLDERS)
        for folder in FOLDERS:
            answer, documents = stated[folder], printed[folder]
            assert set(answer) == {
                "discrepancy",
                "amounts_and_quantities",
                "documents",
                "accepted_requests",
                "vendor",
            }
            kind, line = answer["discrepancy"]["type"], answer["discrepancy"]["line"]
            amounts = {k: decimals(v) for k, v in answer["amounts_and_quantities"].items()}
            assert amounts == amounts_on_paper(kind, line, documents)
            assert answer["documents"] == {
                name: document["document_number"]["value"] for name, document in documents.items()
            }
            assert answer["accepted_requests"] and set(answer["accepted_requests"]) <= REQUESTS
            invoice = documents[under_test(documents)]
            assert answer["vendor"] == invoice["vendor_name"]["value"]

    quietly(check)


def test_the_two_sets_have_the_same_mix() -> None:
    def shape(folder: str) -> tuple[Any, ...]:
        documents = regenerated()[1][folder]
        lines = [len(document["lines"]) for _, document in sorted(documents.items())]
        pages = [document["pages"] for _, document in sorted(documents.items())]
        heads = documents[under_test(documents)]["igst"]["value"] is None
        kind = answers()[folder]["discrepancy"]["type"]
        return (kind, sorted(documents), lines, pages, heads if kind == "total_error" else None)

    def relative_size(folder: str) -> tuple[Decimal, Decimal]:
        """The size of the difference, relative and in rupees."""
        amounts = answers()[folder]["amounts_and_quantities"]
        kind = answers()[folder]["discrepancy"]["type"]
        part, whole, rupees = {
            "price_variance": (
                "difference_per_unit",
                "ordered_unit_price",
                "difference_before_gst",
            ),
            "quantity_over_received": ("excess_quantity", "invoiced_quantity", "excess_before_gst"),
            "total_error": ("difference", "correct_total", "difference"),
        }[kind]
        return Decimal(amounts[part]) / Decimal(amounts[whole]), Decimal(amounts[rupees])

    def check() -> None:
        kinds = [answers()[folder]["discrepancy"]["type"] for folder in FOLDERS]
        first, second = kinds[:5], kinds[5:]
        assert sorted(first) == sorted(second) == sorted(LISTED_ORDER)
        assert first != second and LISTED_ORDER not in (first, second)
        for kind in LISTED_ORDER:
            a, b = FOLDERS[first.index(kind)], FOLDERS[5 + second.index(kind)]
            assert shape(a) == shape(b)
            assert answers()[a]["accepted_requests"] == answers()[b]["accepted_requests"]
            if kind not in ("missing_receipt", "duplicate"):
                for size_a, size_b in zip(relative_size(a), relative_size(b), strict=True):
                    assert Decimal("0.8") <= size_a / size_b <= Decimal("1.25")
            totals = [
                number(documents[under_test(documents)]["grand_total"])
                for documents in (regenerated()[1][a], regenerated()[1][b])
            ]
            assert Decimal("0.8") <= totals[0] / totals[1] <= Decimal("1.25")
        vendors = [answers()[folder]["vendor"] for folder in FOLDERS]
        assert len(set(vendors)) == 10

        def item_codes(folders: list[str]) -> set[str]:
            documents = [regenerated()[1][folder]["po.pdf"] for folder in folders]
            return {line["item_code"]["value"] for d in documents for line in d["lines"]}

        assert not item_codes(FOLDERS[:5]) & item_codes(FOLDERS[5:])

    quietly(check)


def test_the_generator_rules_hold_for_all_80_case_sets() -> None:
    def check() -> None:
        printed = regenerated()[1]
        everything = [gold(case, name) for case in CASES for name in pdf_names(case)]
        everything += [d for documents in printed.values() for d in documents.values()]
        numbers = Counter(
            d["document_number"]["value"] for d in everything if d["doc_type"] != "invoice"
        )
        assert max(numbers.values()) == 1

        invoices = [(case["id"], invoice) for case, invoice in all_invoices()]
        timed = [
            (folder, d)
            for folder in FOLDERS
            for d in of_type([*printed[folder].values()], "invoice")
        ]
        for (home_a, a), (home_b, b) in combinations([*invoices, *timed], 2):
            if home_a == home_b or home_b not in FOLDERS:  # test_dataset.py covers the 70
                continue
            assert a["document_number"]["value"] != b["document_number"]["value"]
            assert supplier(a) != supplier(b) or surely_apart(a, b)

        master = {vendor["gstin"] for vendor in MANIFEST["vendors"]}
        for folder in FOLDERS:
            accepted: Counter[str] = Counter()
            for name, document in printed[folder].items():
                assert document["vendor_gstin"]["value"] in master
                for match in NUMERIC_DATE.finditer(" ".join(page_texts(TIMING / folder / name))):
                    assert max(int(match[1]), int(match[2])) > 12
                if document["doc_type"] == "invoice":
                    issued = date.fromisoformat(document["document_date"]["value"])
                    assert date(2026, 7, 1) <= issued <= date(2026, 12, 15)
                    assert {number(line["tax_rate"]) for line in document["lines"]} == {Decimal(18)}
                elif document["doc_type"] == "goods_receipt":
                    for line in document["lines"]:
                        accepted[line["item_code"]["value"]] += int(number(line["accepted_qty"]))
            for line in printed[folder]["po.pdf"]["lines"]:
                assert line["goods_or_service"]["value"] == "goods"
                assert accepted[line["item_code"]["value"]] <= number(line["qty"])

    quietly(check)


def test_timing_sets_use_dev_layouts_and_stay_out_of_the_scored_dataset() -> None:
    from generators.cases_timing import TIMING_CASES

    assert {INVOICE_LAYOUTS[case.layout][0] for case in TIMING_CASES} == {"dev"}
    assert len(CASES) == 70
    assert not {case.id for case in TIMING_CASES} & {case["id"] for case in CASES}
    assert "timing" not in json.dumps(MANIFEST)
