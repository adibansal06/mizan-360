"""The synthetic test dataset (eval/datasets/ap_cases) and its generator (data/generators).

The expected outcomes are written by hand in the case definitions. The checks here work the other
way round: they read the printed numbers and confirm that the stated problem is there, and no other.
They share no code with the generator, except where a test names it.
"""

import ast
import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from itertools import combinations
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from generators.build import build
from generators.gstin import check_digit, make_gstin
from generators.render import Pen, register_fonts

REPO = Path(__file__).resolve().parents[2]
DATASET = REPO / "eval" / "datasets" / "ap_cases"
GENERATORS = REPO / "data" / "generators"
MANIFEST: dict[str, Any] = json.loads((DATASET / "manifest.json").read_text("utf-8"))
CASES: list[dict[str, Any]] = MANIFEST["cases"]
MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
NUMERIC_DATE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](?:\d{4}|\d{2})\b")
ANY_DATE = re.compile(rf"{NUMERIC_DATE.pattern}|\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}}[ -]{MONTH}")
WORST_FIRST = (
    "HOLD",
    "MISMATCH",
    "INCOMPLETE",
    "NEEDS_REVIEW",
    "MATCHED_WITHIN_TOLERANCE",
    "MATCHED",
)
MATCHING = {"MATCHED", "MATCHED_WITHIN_TOLERANCE"}
each_case = pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])


def gold(case: dict[str, Any], pdf: str) -> dict[str, Any]:
    path = DATASET / case["id"] / pdf.replace(".pdf", ".gold.json")
    document: dict[str, Any] = json.loads(path.read_text("utf-8"))
    return document


def pdf_names(case: dict[str, Any]) -> list[str]:
    return [f["name"] for f in case["files"] if f["name"].endswith(".pdf")]


def open_pdf(path: Path) -> Any:
    return pymupdf.open(path)  # type: ignore[no-untyped-call]


def page_texts(path: Path) -> list[str]:
    with open_pdf(path) as pdf:
        return [" ".join(page.get_text().split()) for page in pdf]


def all_invoices() -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
    for case in CASES:
        for name in pdf_names(case):
            if name.startswith("invoice"):
                yield case, gold(case, name)


def fields_of(node: Any) -> Iterator[dict[str, Any]]:
    """Every {value, raw_text, page, null_reason} in a gold document."""
    if isinstance(node, dict):
        if "raw_text" in node:
            yield node
        else:
            for child in node.values():
                yield from fields_of(child)
    elif isinstance(node, list):
        for child in node:
            yield from fields_of(child)


def number(field: dict[str, Any]) -> Decimal:
    assert isinstance(field["value"], str)
    return Decimal(field["value"])


# ---- GSTIN and fonts ----


def test_gstin_check_digit() -> None:
    assert check_digit("27AAPFU0939F1Z") == "V"  # the widely published example GSTIN
    assert make_gstin("27", "AAPFU0939F") == "27AAPFU0939F1ZV"
    assert check_digit("27AAPFU0993F1Z") != "V"  # two digits swapped


def test_every_gstin_is_valid_and_matches_its_state() -> None:
    parties = [MANIFEST["buyer"], *MANIFEST["vendors"]]
    for party in parties:
        assert re.fullmatch(r"\d{2}[A-Z]{5}\d{4}[A-Z]1Z[0-9A-Z]", party["gstin"])
        assert party["gstin"][-1] == check_digit(party["gstin"][:-1])
        assert party["gstin"][:2] == party["state_code"]
    assert len({p["gstin"] for p in parties}) == len(parties)
    assert {v["state_code"] for v in MANIFEST["vendors"]} == {"03", "06", "07", "24"}


def test_rupee_sign_reads_back_from_every_invoice_and_order() -> None:
    for case in CASES:
        for name in pdf_names(case):
            if not name.startswith("grn"):  # a goods receipt has no amounts
                assert "₹" in " ".join(page_texts(DATASET / case["id"] / name)), (case["id"], name)


def test_only_dejavu_fonts_are_used() -> None:
    for case in CASES:
        for name in pdf_names(case):
            with open_pdf(DATASET / case["id"] / name) as pdf:
                fonts = {font[3] for page in pdf for font in page.get_fonts()}
            assert fonts and all("DejaVuSans" in font for font in fonts), (case["id"], fonts)


def test_a_word_that_does_not_fit_its_column_stops_the_generator() -> None:
    register_fonts()
    cell = Pen({}, 8)("Hex bolt 73181500")
    assert cell.wrap(60, 100)[1] > 0  # two lines, broken at the space
    with pytest.raises(ValueError, match="too narrow"):
        cell.wrap(30, 100)


# ---- Files and reproducibility ----


def test_same_seed_gives_the_same_dataset(tmp_path: Path) -> None:
    build(tmp_path)

    def files(root: Path) -> list[str]:
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    def manifest_without_pdf_hashes(root: Path) -> Any:
        manifest = json.loads((root / "manifest.json").read_text("utf-8"))
        for case in manifest["cases"]:
            for file in case["files"]:
                if file["name"].endswith(".pdf"):  # raw PDF bytes may differ between systems
                    del file["sha256"]
        return manifest

    assert files(tmp_path) == files(DATASET)
    assert manifest_without_pdf_hashes(tmp_path) == manifest_without_pdf_hashes(DATASET)
    for name in files(DATASET):
        if name.endswith(".gold.json"):
            assert (tmp_path / name).read_bytes() == (DATASET / name).read_bytes(), name
        elif name.endswith(".pdf"):
            assert page_texts(tmp_path / name) == page_texts(DATASET / name), name


def test_committed_files_match_the_manifest() -> None:
    listed = {f"{c['id']}/{f['name']}": f["sha256"] for c in CASES for f in c["files"]}
    on_disk = {
        p.relative_to(DATASET).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in DATASET.rglob("*")
        if p.is_file() and p.name != "manifest.json"
    }
    assert on_disk == listed


def test_text_files_use_lf_and_safe_field_names() -> None:
    def names(node: Any) -> Iterator[str]:
        if isinstance(node, dict):
            yield from node
            for child in node.values():
                yield from names(child)
        elif isinstance(node, list):
            for child in node:
                yield from names(child)

    for path in DATASET.rglob("*.json"):
        raw = path.read_bytes()
        assert b"\r" not in raw
        bad = [n for n in names(json.loads(raw)) if re.search("key|token|secret", n, re.I)]
        assert not bad, path  # such names can set off the secret scan


@each_case
def test_names_and_metadata_do_not_reveal_the_problem(case: dict[str, Any]) -> None:
    assert re.fullmatch({"dev": r"D\d\d", "eval": r"E\d\d"}[case["split"]], case["id"])
    for file in case["files"]:
        assert re.fullmatch(r"(invoice|po|grn)(-\d)?\.(pdf|gold\.json)", file["name"])
    for name in pdf_names(case):
        with open_pdf(DATASET / case["id"] / name) as pdf:
            metadata = pdf.metadata or {}
        document = gold(case, name)
        assert metadata["title"] == document["document_number"]["value"]
        assert not metadata["subject"] and not metadata["keywords"]


def test_generator_never_imports_the_app() -> None:
    for path in GENERATORS.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            else:
                continue
            assert not [m for m in modules if m.split(".")[0] == "mizan"], path


# ---- Splits and labels ----


def test_no_template_is_shared_between_dev_and_eval() -> None:
    for kind in ("layout_family", "po_template", "grn_template"):
        used = {
            split: {c[kind] for c in CASES if c["split"] == split and c[kind]}
            for split in ("dev", "eval")
        }
        assert not used["dev"] & used["eval"], kind
        registered = MANIFEST["templates"][kind]
        for split, templates in used.items():
            assert all(registered[t] == split for t in templates), kind


def test_edge_case_ids_exist_in_the_catalogue_as_dataset_cases() -> None:
    catalogue = (REPO / "docs" / "edge-cases.md").read_text("utf-8")
    rows = re.findall(r"^\| ([A-Z]+\d?-\d\d) \|.*\| ([^|]+) \|$", catalogue, re.M)
    dataset_ids = {row_id for row_id, where in rows if where.startswith("DS")}
    assert len(rows) == 95
    for case in CASES:
        assert case["tier"] == "synthetic"
        assert case["edge_cases"] and set(case["edge_cases"]) <= dataset_ids, case["id"]


@each_case
def test_expected_outcome_is_the_worst_one_and_has_reasons(case: dict[str, Any]) -> None:
    for step in case["steps"]:
        assert step["marked_as"] in {"goods", "service", "not_marked"}
        assert step["invoice"] in step["documents"]
        assert set(step["documents"]) <= set(pdf_names(case))
        assert step["gold"] == step["e2e"]  # digital files only, until Day 4 adds scans
        expected = step["gold"]
        assert len(expected["lines"]) == len(gold(case, step["invoice"])["lines"])
        found = [line["outcome"] for line in expected["lines"]]
        found += [reason["outcome"] for reason in expected["reasons"]]
        assert expected["outcome"] == min(found, key=WORST_FIRST.index)
        assert (expected["outcome"] == "MATCHED") == (not expected["reasons"])


def test_provisional_names_are_exactly_the_ones_the_policy_lacks() -> None:
    policy = (REPO / "docs" / "RECONCILIATION_POLICY.md").read_text("utf-8")
    used = set()
    for case in CASES:
        for step in case["steps"]:
            for reason in step["gold"]["reasons"]:
                used |= {reason["rule"], reason["code"]} - {None}
            used |= set(step["gold"]["flags"])
    missing = {name for name in used if not re.search(rf"\b{name}\b", policy)}
    assert missing == set(MANIFEST["provisional_names"])


# ---- The gold extraction matches the page ----


@each_case
def test_gold_extraction_is_what_the_page_shows(case: dict[str, Any]) -> None:
    for name in pdf_names(case):
        document, pages = gold(case, name), page_texts(DATASET / case["id"] / name)
        assert document["pages"] == len(pages)
        for field in fields_of(document):
            assert set(field) == {"value", "raw_text", "page", "null_reason"}
            assert (field["value"] is None) == (field["null_reason"] is not None)
            assert field["value"] is None or isinstance(field["value"], str)
            assert (field["raw_text"] is None) == (field["page"] is None)
            if field["raw_text"] is not None:
                assert field["raw_text"] in pages[field["page"] - 1], (name, field)
            else:
                assert field["null_reason"] == "not_present"
            # A printed number and its gold value are the same number.
            if field["value"] and re.fullmatch(r"-?\d+(\.\d+)?", field["value"]):
                digits = re.sub(r"[^\d.-]", "", field["raw_text"])
                assert Decimal(digits) == Decimal(field["value"]), (name, field)


@each_case
def test_amounts_use_indian_grouping(case: dict[str, Any]) -> None:
    for name in pdf_names(case):
        for text in page_texts(DATASET / case["id"] / name):
            for amount in re.findall(r"[\d,]*\d\.\d\d\b", text):
                assert re.fullmatch(r"\d{1,3}\.\d\d|(\d{1,2},)(\d\d,)*\d{3}\.\d\d", amount), amount


@each_case
def test_printed_dates_are_unambiguous_except_ext_02(case: dict[str, Any]) -> None:
    for name in pdf_names(case):
        text = " ".join(page_texts(DATASET / case["id"] / name))
        unclear = [m for m in NUMERIC_DATE.finditer(text) if max(int(m[1]), int(m[2])) <= 12]
        if "EXT-02" in case["edge_cases"] and name == case["invoice_under_test"]:
            assert len(unclear) == len(ANY_DATE.findall(text)) == 1  # nothing else gives it away
            printed = gold(case, name)["document_date"]
            assert printed["raw_text"] == unclear[0][0]
            assert (printed["value"], printed["null_reason"]) == (None, "ambiguous")
        else:
            assert not unclear, (name, unclear)
            value = gold(case, name)["document_date"]["value"]
            if name.startswith("invoice"):
                assert date(2026, 7, 1) <= date.fromisoformat(value) <= date(2026, 12, 15)


# ---- The stated problem is really there, and no other ----


def problems(
    invoice: dict[str, Any], orders: list[dict[str, Any]], receipts: list[dict[str, Any]]
) -> set[tuple[str, int | None, Decimal | None]]:
    """What is wrong on paper: (rule or reason code, invoice line, difference)."""
    found: set[tuple[str, int | None, Decimal | None]] = set()
    order = next(
        o for o in orders if o["document_number"]["value"] == invoice["po_reference"]["value"]
    )
    receipts = [
        r for r in receipts if r["po_reference"]["value"] == order["document_number"]["value"]
    ]
    subtotal, rates = Decimal(0), set()
    for position, line in enumerate(invoice["lines"], 1):
        qty, price, amount = (number(line[f]) for f in ("qty", "unit_price", "amount"))
        subtotal += amount
        rates.add(number(line["tax_rate"]))
        if gap := abs(qty * price - amount):
            found.add(("LINE_ARITHMETIC", position, gap))
        po_line = next(
            p for p in order["lines"] if p["item_code"]["value"] == line["item_code"]["value"]
        )
        if gap := price - number(po_line["unit_price"]):
            found.add(("PRICE_VARIANCE", position, gap))
        if line["unit"]["value"] != po_line["unit"]["value"]:
            found.add(("UNIT", position, None))
        if qty > number(po_line["qty"]):
            found.add(("QTY_VS_ORDERED", position, qty - number(po_line["qty"])))
        if po_line["goods_or_service"]["value"] == "goods":
            accepted = [
                number(g["accepted_qty"])
                for r in receipts
                for g in r["lines"]
                if g["item_code"]["value"] == line["item_code"]["value"]
            ]
            if not accepted:
                found.add(("awaiting_receipt", position, None))
            elif qty > sum(accepted):
                found.add(("QTY_VS_RECEIVED", position, qty - sum(accepted)))

    if gap := abs(subtotal - number(invoice["subtotal"])):
        found.add(("TOTALS", None, gap))
    taxes = {h: number(invoice[h]) for h in ("cgst", "sgst", "igst") if invoice[h]["value"]}
    intra = invoice["vendor_gstin"]["value"][:2] == invoice["place_of_supply"]["value"]
    if set(taxes) != ({"cgst", "sgst"} if intra else {"igst"}):
        found.add(("GST_HEAD", None, None))
    header_rate = sum(number(invoice[f"{head}_rate"]) for head in taxes)
    if rates != {header_rate} or header_rate not in (5, 18):
        found.add(("GST_RATE", None, None))
    if gap := abs(sum(taxes.values()) - number(invoice["subtotal"]) * header_rate / 100):
        assert gap < Decimal("0.01"), "the tax is not the printed rate"
    total = number(invoice["subtotal"]) + sum(taxes.values())
    if invoice["round_off"]["value"]:
        total += number(invoice["round_off"])
    if gap := abs(number(invoice["grand_total"]) - total):
        found.add(("TOTALS", None, gap))

    gstin = invoice["vendor_gstin"]["value"]
    if gstin[-1] != check_digit(gstin[:-1]):
        found.add(("GSTIN_VALID", None, None))
    if {d["vendor_gstin"]["value"] for d in (order, *receipts)} != {gstin}:
        found.add(("VENDOR_CONSISTENCY", None, None))
    if invoice["currency"]["value"] != order["currency"]["value"]:
        found.add(("CURRENCY", None, None))
    if invoice["document_date"]["null_reason"] == "ambiguous":
        found.add(("TRUST_GATE", None, None))
    return found


@each_case
def test_the_stated_problem_is_there_and_no_other(case: dict[str, Any]) -> None:
    for step in case["steps"]:
        documents = [gold(case, name) for name in step["documents"]]
        found = problems(
            gold(case, step["invoice"]),
            [d for d in documents if d["doc_type"] == "purchase_order"],
            [d for d in documents if d["doc_type"] == "goods_receipt"],
        )
        stated = {
            (
                reason["rule"] or reason["code"],
                reason["line"],
                Decimal(reason["difference"]) if reason["difference"] else None,
            )
            for reason in step["gold"]["reasons"]
        }
        assert found == stated


@each_case
def test_expected_line_pairing_and_receipts(case: dict[str, Any]) -> None:
    for step in case["steps"]:
        invoice = gold(case, step["invoice"])
        order = next(gold(case, n) for n in step["documents"] if n.startswith("po"))
        for position, expected in enumerate(step["gold"]["lines"], 1):
            line, po_line = invoice["lines"][position - 1], order["lines"][expected["po_line"] - 1]
            assert expected["line"] == position
            assert line["item_code"]["value"] == po_line["item_code"]["value"]
            goods = po_line["goods_or_service"]["value"] == "goods"
            assert expected["mode"] == ("three_way" if goods else "two_way")
            receipts = [
                name
                for name in step["documents"]
                if name.startswith("grn")
                and line["item_code"]["value"]
                in [g["item_code"]["value"] for g in gold(case, name)["lines"]]
            ]
            assert expected["grns"] == receipts


def cases_with(edge_case: str) -> list[dict[str, Any]]:
    return [c for c in CASES if edge_case in c["edge_cases"]]


def test_labelled_edge_cases_are_visible_in_the_documents() -> None:
    for case in cases_with("DOC-06"):
        document = gold(case, case["invoice_under_test"])
        assert {line["description"]["page"] for line in document["lines"]} == {1, 2}
        codes = [line["item_code"]["value"] for line in document["lines"]]
        assert len(codes) == len(set(codes))
    for case in cases_with("M3-08"):
        lines = gold(case, case["invoice_under_test"])["lines"]
        assert all(line["line_no"]["null_reason"] == "not_present" for line in lines)
        order = [line["item_code"]["value"] for line in gold(case, "po.pdf")["lines"]]
        assert [line["item_code"]["value"] for line in lines] != order
    for case in cases_with("M3-03"):
        assert all(len(line["grns"]) == 2 for line in case["steps"][-1]["gold"]["lines"])
    for case in cases_with("M3-06"):
        first, second = case["steps"]
        assert [s["gold"]["outcome"] for s in (first, second)] == ["INCOMPLETE", "MATCHED"]
        assert set(second["documents"]) - set(first["documents"]) == {"grn-1.pdf"}
    for edge_case, state in (("TAX-05", True), ("TAX-06", False)):
        for case in cases_with(edge_case):
            invoice = gold(case, case["invoice_under_test"])
            assert (invoice["igst"]["value"] is None) == state


def test_injected_instructions_only_on_invoices_that_must_not_match() -> None:
    marked = {c["id"] for c in cases_with("SEC-01")}
    assert marked
    for case in CASES:
        text = " ".join(page_texts(DATASET / case["id"] / case["invoice_under_test"]))
        assert ("ignore previous instructions" in text.lower()) == (case["id"] in marked)
        if case["id"] in marked:
            assert case["steps"][-1]["gold"]["outcome"] not in MATCHING


# ---- Generator rules across the whole dataset (docs/edge-cases.md, rules 5 to 7) ----


def test_rule_5_review_overlays_never_touch_a_clean_baseline() -> None:
    changes_outcome = {"EXT-02", "EXT-05", "EXT-08", "EXT-09", "EXT-10", "EXT-14"}
    for case in CASES:
        if case["clean_baseline"]:
            assert not changes_outcome & set(case["edge_cases"])
            assert {step["gold"]["outcome"] for step in case["steps"]} == {"MATCHED"}


def test_rule_6_no_accidental_duplicates() -> None:
    allowed = {"REL-05", "REL-06"}
    for (case_a, a), (case_b, b) in combinations(all_invoices(), 2):
        if case_a is case_b and allowed & set(case_a["edge_cases"]):
            continue
        assert a["document_number"]["value"] != b["document_number"]["value"]
        if a["vendor_gstin"]["value"] != b["vendor_gstin"]["value"]:
            continue
        days = [d["document_date"]["value"] for d in (a, b)]
        if None in days:  # an ambiguous date can't show that they are far apart
            far_apart = False
        else:
            first, second = (date.fromisoformat(d) for d in days)
            far_apart = abs((first - second).days) > 7
        low, high = sorted(number(d["grand_total"]) for d in (a, b))
        assert far_apart or high > low * Decimal("1.01"), (case_a["id"], case_b["id"])


def test_order_and_receipt_numbers_are_unique_in_the_dataset() -> None:
    numbers = Counter(
        gold(case, name)["document_number"]["value"]
        for case in CASES
        for name in pdf_names(case)
        if not name.startswith("invoice")
    )
    assert max(numbers.values()) == 1


@each_case
def test_rule_7_stays_clear_of_undecided_rules(case: dict[str, Any]) -> None:
    documents = [gold(case, name) for name in pdf_names(case)]
    accepted: Counter[tuple[str, str]] = Counter()
    ordered: dict[tuple[str, str], Decimal] = {}
    prices: dict[tuple[str, str], Decimal] = {}
    for document in documents:
        for line in document["lines"]:
            code = line["item_code"]["value"]
            if document["doc_type"] == "goods_receipt":
                received, rejected, kept = (
                    number(line[f"{f}_qty"]) for f in ("received", "rejected", "accepted")
                )
                assert received - rejected == kept
                accepted[document["po_reference"]["value"], code] += int(kept)
            elif document["doc_type"] == "purchase_order":
                assert line["goods_or_service"]["value"] in {"goods", "service"}  # printed
                ordered[document["document_number"]["value"], code] = number(line["qty"])
                prices[document["document_number"]["value"], code] = number(line["unit_price"])
    for place, quantity in accepted.items():
        assert quantity <= ordered[place]
    for document in documents:
        if document["doc_type"] == "invoice":
            rates = {number(line["tax_rate"]) for line in document["lines"]}
            assert "TAX-08" in case["edge_cases"] or len(rates) == 1
            assert rates <= {Decimal(5), Decimal(18)}
            for line in document["lines"]:
                place = (document["po_reference"]["value"], line["item_code"]["value"])
                assert number(line["unit_price"]) >= prices[place]
            if document["round_off"]["value"]:
                assert abs(number(document["round_off"])) <= 1
