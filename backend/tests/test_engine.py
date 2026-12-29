"""The matching rules, on made-up numbers (docs/RECONCILIATION_POLICY.md, sections 2 and 3)."""

import ast
import inspect
import json
from collections.abc import Callable
from decimal import Decimal
from itertools import permutations
from pathlib import Path
from typing import Any
from uuid import UUID, uuid5

import pytest
from pydantic import ValidationError

from mizan.reconciliation import engine, gst
from mizan.reconciliation.engine import (
    Billed,
    EarlierInvoice,
    InvoiceLineIn,
    OrderIn,
    OrderLineIn,
    Printed,
    ReceiptIn,
    ReceiptLineIn,
    ReconInput,
    Result,
    RuleConfig,
    reconcile,
)

POLICY = {
    "price_pct": "1", "price_abs": "50.00", "line_abs": "1.00", "total_abs": "1.00",
    "qty_tol": "0", "dup_amount_pct": "1", "dup_days": "7",
}  # fmt: skip
CONFIG = RuleConfig.model_validate(POLICY)


def uid(name: str) -> UUID:
    return uuid5(UUID(int=0), name)


def billed(code: str | None, qty: Any, price: Any, position: int = 1, **more: Any) -> InvoiceLineIn:
    """A row whose amount is right, unless another one is given."""
    right = None if None in (qty, price) else Decimal(qty) * Decimal(price)
    values = {"unit": "NOS", "tax_rate": "18", "amount": right, **more}
    return InvoiceLineIn(
        id=uid(f"i{position}"), position=position, item_code=code, qty=qty, unit_price=price,
        **values,
    )  # fmt: skip


def ordered(code: str | None, qty: Any, price: Any, position: int = 1, **more: Any) -> OrderLineIn:
    values = {"line_no": str(position), "receipt_required": True, "unit": "NOS", **more}
    return OrderLineIn(
        id=uid(f"o{position}"), position=position, item_code=code, qty=qty, unit_price=price,
        **values,
    )  # fmt: skip


def receipt(number: str, *lines: tuple[str | None, Any], **more: Any) -> ReceiptIn:
    return ReceiptIn(
        document_id=uid(number), number=number,
        lines=[
            ReceiptLineIn(position=n, item_code=code, accepted_qty=qty)
            for n, (code, qty) in enumerate(lines, start=1)
        ],
        **more,
    )  # fmt: skip


def printed(lines: list[InvoiceLineIn], **changes: Any) -> Printed:
    """The right sums for these rows: 18% IGST, from Haryana (06) to Punjab (03)."""
    subtotal = sum((line.amount or Decimal(0) for line in lines), Decimal(0))
    tax = engine.cents(subtotal * 18 / 100)
    values: dict[str, Any] = {
        "subtotal": subtotal, "tax_total": tax, "igst_rate": "18", "igst": tax,
        "grand_total": subtotal + tax, "vendor_gstin": "06ZQDCU0000D1ZN",
        "buyer_gstin": "03ZQXCN0000K1Z1", "place_of_supply": "03",
        **changes,
    }  # fmt: skip
    return Printed(**values)


def case(**changes: Any) -> ReconInput:
    """100 of item A ordered at 100.00, received and invoiced. Vendor confirmed."""
    values: dict[str, Any] = {
        "invoice_id": uid("invoice"),
        "number": "INV-1",
        "po_reference": "PO-1",
        "currency": "INR",
        "lines": [billed("A", 100, "100.00")],
        "vendor_confirmed": True,
        "orders_found": 1,
        "order": order(ordered("A", 100, "100.00")),
        "receipts": [receipt("GRN-1", ("A", 100))],
        "earlier": [],
        "not_built": [],
        "gst_rates": list(gst.RATES),
        "state_codes": list(gst.STATE_CODES),
        "document_date": "2026-10-01",
        **changes,
    }
    values.setdefault("printed", printed(values["lines"]))
    if values["order"] is None and "orders_found" not in changes:
        values["orders_found"] = 0
    return ReconInput(**values)


def order(*lines: OrderLineIn, **more: Any) -> OrderIn:
    values = {"currency": "INR", "buyer_gstin": "03ZQXCN0000K1Z1", **more}
    return OrderIn(document_id=uid("po"), number="PO-1", lines=list(lines), **values)


def service(price: str = "100.00", qty: Any = 100) -> dict[str, Any]:
    return {"order": order(ordered("A", qty, price, receipt_required=False)), "receipts": []}


def found(result: Result) -> list[tuple[str, str | None, int | None]]:
    """(outcome, rule or code, line) of every reason."""
    return [(r.outcome, r.rule or r.code, r.line) for r in result.reasons]


def run(config: RuleConfig = CONFIG, **changes: Any) -> Result:
    return reconcile(case(**changes), config)


def test_everything_agrees() -> None:
    result = run()
    assert (result.outcome, result.reasons) == ("MATCHED", [])
    [line] = result.lines
    assert (line.mode, line.outcome, line.po_line) == ("three_way", "MATCHED", "1")
    assert [line.ordered, line.accepted, line.invoiced, line.invoiced_before] == [100, 100, 100, 0]
    assert [r.number for r in line.receipts] == ["GRN-1"]


# ---- Price: both limits must pass ----


@pytest.mark.parametrize(
    ("name", "po", "invoice", "outcome"),
    [
        ("M2-09: within 1%, more than 50", "10000", "10060", "MISMATCH"),
        ("M2-10: within 50, more than 1%", "100", "102", "MISMATCH"),
        ("exactly 1%", "100.00", "101.00", "MATCHED_WITHIN_TOLERANCE"),
        ("0.01 above 1%", "100.00", "101.01", "MISMATCH"),
        ("exactly 50", "10000.00", "10050.00", "MATCHED_WITHIN_TOLERANCE"),
        ("0.01 above 50", "10000.00", "10050.01", "MISMATCH"),
        ("both limits at once", "5000.00", "5050.00", "MATCHED_WITHIN_TOLERANCE"),
        ("below the order price, within", "100.00", "99.00", "MATCHED_WITHIN_TOLERANCE"),
        ("below the order price, beyond", "100.00", "98.99", "MISMATCH"),
        ("written differently", "100", "100.00", "MATCHED"),
        ("a free item", "0", "0.01", "MISMATCH"),
    ],
)
def test_price(name: str, po: str, invoice: str, outcome: str) -> None:
    result = run(lines=[billed("A", 100, invoice)], **service(po))
    assert result.outcome == outcome, name
    assert found(result) == ([] if outcome == "MATCHED" else [(outcome, "PRICE_VARIANCE", 1)])
    if result.reasons:
        assert result.reasons[0].difference == abs(Decimal(po) - Decimal(invoice))


def test_a_price_reason_says_both_values_the_difference_and_the_limits() -> None:
    [reason] = run(lines=[billed("A", 100, "8925.00")], **service("8500.00")).reasons
    assert reason.sentence == (
        "Line 1: the invoice price is ₹8,925.00 and the price on order PO-1 is ₹8,500.00."
        " The difference of ₹425.00 is over the limit. It must be within both ₹50.00 and 1% of the"
        " order price (₹85.00)."
    )
    assert (reason.limits, reason.version) == (
        {"price_pct": "1", "price_abs": "50.00"},
        engine.VERSION,
    )


# ---- Quantity ----


def test_more_than_was_accepted() -> None:
    result = run(
        order=order(ordered("A", 120, "100.00")),
        lines=[billed("A", 120, "100.00")],
    )
    [reason] = result.reasons
    assert (reason.outcome, reason.rule) == ("MISMATCH", "QTY_VS_RECEIVED")
    assert reason.difference == 20
    assert reason.sentence == (
        "Line 1: 120 invoiced, but only 100 accepted on order PO-1 (receipt GRN-1)."
        " The excess of 20 is over the limit of 0."
    )


def test_receipts_and_earlier_invoices_add_up() -> None:
    changes: dict[str, Any] = {
        "receipts": [receipt("GRN-2", ("A", 40)), receipt("GRN-1", ("A", 60))],
        "earlier": [EarlierInvoice(number="INV-0", lines=[Billed(item_code="A", qty=30)])],
    }
    assert run(lines=[billed("A", 70, "100.00")], **changes).outcome == "MATCHED"
    result = run(lines=[billed("A", 80, "100.00")], **changes)
    assert result.reasons[0].sentence == (
        "Line 1: 110 invoiced (80 here and 30 on earlier invoices: INV-0), but only 100 accepted"
        " on order PO-1 (receipts GRN-1, GRN-2). The excess of 10 is over the limit of 0."
    )


def test_a_partial_invoice_is_allowed() -> None:
    assert run(lines=[billed("A", 30, "100.00")]).outcome == "MATCHED"


@pytest.mark.parametrize(("extra", "outcome"), [("0", "MISMATCH"), ("1", "MISMATCH"),
                                                ("2", "MATCHED_WITHIN_TOLERANCE")])  # fmt: skip
def test_the_quantity_limit_comes_from_the_policy(extra: str, outcome: str) -> None:
    config = RuleConfig.model_validate({**POLICY, "qty_tol": extra})
    assert run(config, lines=[billed("A", 102, "100.00")]).outcome == outcome


def test_services_are_compared_with_the_order() -> None:
    result = run(lines=[billed("A", 101, "100.00")], **service())
    assert found(result) == [("MISMATCH", "QTY_VS_ORDERED", 1)]
    assert result.lines[0].mode == "two_way"
    assert result.lines[0].accepted is None


@pytest.mark.parametrize(
    "receipts", [[], [receipt("GRN-1", ("B", 5))]], ids=["none", "only for another line"]
)
def test_goods_without_a_receipt_wait_and_are_never_two_way(receipts: list[ReceiptIn]) -> None:
    both = order(ordered("A", 100, "100.00"), ordered("B", 5, "1.00", 2))
    result = run(order=both, receipts=receipts)
    assert found(result) == [("INCOMPLETE", "awaiting_receipt", 1)]
    assert (result.lines[0].mode, result.lines[0].outcome) == ("three_way", "INCOMPLETE")


def test_everything_rejected_on_arrival_is_a_mismatch_not_a_wait() -> None:
    assert found(run(receipts=[receipt("GRN-1", ("A", 0))])) == [("MISMATCH", "QTY_VS_RECEIVED", 1)]


def test_one_receipt_without_an_accepted_quantity_leaves_the_quantity_unchecked() -> None:
    receipts = [receipt("GRN-1", ("A", 40)), receipt("GRN-2", ("A", None))]
    result = run(receipts=receipts)  # 100 invoiced: 40 isn't all that was accepted
    assert found(result) == [("NEEDS_REVIEW", "TRUST_GATE", 1)]
    assert "accepted qty on receipt GRN-2" in result.reasons[0].sentence
    assert result.lines[0].accepted is None


def test_the_order_does_not_say_goods_or_service() -> None:
    result = run(order=order(ordered("A", 100, "100.00", receipt_required=None)))
    assert found(result) == [("NEEDS_REVIEW", "goods_or_service_unknown", 1)]
    assert result.lines[0].mode is None


# ---- No order, or more than one ----


@pytest.mark.parametrize("reference", ["PO-9", None])
def test_no_order(reference: str | None) -> None:
    result = run(order=None, receipts=[], po_reference=reference)
    assert found(result) == [("HOLD", "awaiting_classification", None)]
    assert [(line.mode, line.outcome) for line in result.lines] == [(None, None)]
    assert {"PRICE_VARIANCE", "QTY_VS_RECEIVED", "QTY_VS_ORDERED"} <= set(result.not_checked)
    assert ("PO-9" in result.reasons[0].sentence) is (reference is not None)


def test_two_orders_with_one_number() -> None:
    result = run(order=None, orders_found=2, receipts=[])
    assert found(result) == [("NEEDS_REVIEW", "several_orders", None)]


# ---- Pairing lines ----

TWO = order(ordered("A", 100, "100.00"), ordered("B", 100, "7.00", 2))


def test_lines_are_paired_by_item_code_never_by_their_own_number() -> None:
    result = run(
        order=TWO,
        lines=[billed(" b", 5, "7.00", 1), billed("A", 5, "100.00", 2)],
        receipts=[receipt("GRN-1", ("B", 5), ("A", 5))],
    )
    assert result.outcome == "MATCHED"
    assert [line.po_line for line in result.lines] == ["2", "1"]


def test_an_explicit_order_line_comes_first() -> None:
    same = order(ordered("A", 100, "100.00"), ordered("A", 100, "90.00", 2))
    changes: dict[str, Any] = {"order": same, "receipts": [
        ReceiptIn(document_id=uid("g"), number="G",
                  lines=[ReceiptLineIn(position=1, po_line="2", item_code="A", accepted_qty=100)])
    ]}  # fmt: skip
    result = run(lines=[billed("A", 100, "90.00", po_line="2")], **changes)
    assert (result.outcome, result.lines[0].po_line) == ("MATCHED", "2")
    assert found(run(**changes)) == [
        ("NEEDS_REVIEW", "line_ambiguous", 1)
    ]  # the item code alone can't tell


@pytest.mark.parametrize(
    ("line", "code"),
    [
        (billed("Z", 1, "1.00"), "line_unpaired"),
        (billed(None, 1, "1.00"), "line_unpaired"),
        (billed("A", 1, "1.00", po_line="2"), "line_conflict"),
        (billed(None, 1, "1.00", po_line="9"), "line_unpaired"),
    ],
)
def test_a_line_that_cannot_be_paired(line: InvoiceLineIn, code: str) -> None:
    result = run(order=TWO, lines=[line])
    assert found(result) == [("NEEDS_REVIEW", code, 1)]
    assert (result.lines[0].po_line, result.lines[0].outcome) == (None, "NEEDS_REVIEW")


def test_one_order_line_billed_twice_counts_together_and_is_flagged() -> None:
    result = run(lines=[billed("A", 60, "100.00", 1), billed("A", 60, "100.00", 2)])
    assert found(result) == [
        ("MISMATCH", "QTY_VS_RECEIVED", 1), ("MISMATCH", "QTY_VS_RECEIVED", 2),
        ("NEEDS_REVIEW", "line_split", 1), ("NEEDS_REVIEW", "line_split", 2),
    ]  # fmt: skip


# ---- Nothing that is unsure can pass ----


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"vendor_confirmed": False}, ("vendor_unconfirmed", None)),
        ({"unchecked": ["grand_total"]}, ("TRUST_GATE", None)),
        ({"unreadable_pages": [2]}, ("TRUST_GATE", None)),
        ({"lines": [billed("A", 100, "100.00", unchecked=["amount"])]}, ("TRUST_GATE", 1)),
        ({"lines": [billed("A", None, "100.00", amount="10000")]}, ("TRUST_GATE", 1)),
        ({"lines": [billed("A", 100, None, amount="10000")]}, ("TRUST_GATE", 1)),
        ({"lines": [billed("A", 0, "100.00")]}, ("quantity_not_positive", 1)),
        ({"lines": [billed("A", -5, "100.00")]}, ("quantity_not_positive", 1)),
        ({"lines": []}, ("no_lines", None)),
        ({"order": order(ordered("A", 100, None))}, ("TRUST_GATE", 1)),
        ({"order": order(ordered("A", 100, "100", unchecked=["unit_price"]))}, ("TRUST_GATE", 1)),
        ({"order": order(ordered("A", 100, "100"), unchecked=["vendor_gstin"])},
         ("TRUST_GATE", None)),
        ({"order": order(ordered("A", 100, "100"), ordered("B", 1, "1", 2, unchecked=["qty"]))},
         ("TRUST_GATE", None)),
        ({"receipts": [receipt("G", ("A", None))]}, ("TRUST_GATE", 1)),
        ({"receipts": [receipt("G", ("A", 100), unchecked=["document_date"])]},
         ("TRUST_GATE", None)),
        ({"receipts": [receipt("G", ("A", 100), unreadable_pages=[1])]}, ("TRUST_GATE", None)),
        ({"receipts": [receipt("G", ("A", 100), ("Z", 1))]}, ("receipt_unclear", None)),
        ({"earlier": [EarlierInvoice(number="E", lines=[Billed(item_code="Z", qty=1)])]},
         ("earlier_invoice_unclear", None)),
        ({"earlier": [EarlierInvoice(number="E", lines=[Billed(item_code="A", qty=None)])]},
         ("earlier_invoice_unclear", None)),
        ({"earlier": [EarlierInvoice(number="E", lines=[])]}, ("earlier_invoice_unclear", None)),
        ({"earlier": [EarlierInvoice(number="E", unreadable_pages=[2], lines=[])]},
         ("earlier_invoice_unclear", None)),
    ],
)  # fmt: skip
def test_nothing_unsure_can_pass(changes: dict[str, Any], expected: tuple[str, int | None]) -> None:
    result = run(**changes)
    assert result.outcome == "NEEDS_REVIEW"
    assert [(r.rule or r.code, r.line) for r in result.reasons] == [expected]


def test_a_negative_quantity_never_makes_room_for_more() -> None:
    credit = EarlierInvoice(number="E", lines=[Billed(item_code="A", qty=-50)])
    result = run(lines=[billed("A", 120, "100.00")], earlier=[credit])
    assert found(result) == [
        ("MISMATCH", "QTY_VS_RECEIVED", 1), ("NEEDS_REVIEW", "earlier_invoice_unclear", None),
    ]  # fmt: skip


def test_an_unread_service_quantity_on_the_order() -> None:
    assert found(run(**service(qty=None))) == [("NEEDS_REVIEW", "TRUST_GATE", 1)]


# ---- The worst outcome wins, and every reason is kept ----


def test_the_worst_outcome_wins_and_every_reason_is_kept() -> None:
    result = run(
        order=order(ordered("A", 120, "100.00"), ordered("B", 5, "7.00", 2)),
        lines=[billed("A", 120, "110.00"), billed("B", 5, "7.00", 2), billed("Z", 1, "1", 3)],
        vendor_confirmed=False,
    )
    assert result.outcome == "MISMATCH"
    assert found(result) == [
        ("MISMATCH", "PRICE_VARIANCE", 1),
        ("MISMATCH", "QTY_VS_RECEIVED", 1),
        ("INCOMPLETE", "awaiting_receipt", 2),
        ("NEEDS_REVIEW", "vendor_unconfirmed", None),
        ("NEEDS_REVIEW", "line_unpaired", 3),
    ]
    assert [line.outcome for line in result.lines] == ["MISMATCH", "INCOMPLETE", "NEEDS_REVIEW"]


# ---- Checks that don't exist yet ----


def test_a_missing_check_stops_a_match_and_is_named_in_plain_words() -> None:
    result = run(not_built=["TOTALS", "DUPLICATE_HARD"])
    assert result.outcome == "NEEDS_REVIEW"
    [reason] = result.reasons
    assert (reason.code, reason.rule, reason.line) == ("checks_not_built", None, None)
    assert reason.sentence.endswith("totals, the same invoice sent twice.")
    assert set(result.not_checked) >= {"TOTALS", "DUPLICATE_HARD"}


def test_a_worse_outcome_wins_over_a_missing_check() -> None:
    result = run(not_built=["TOTALS"], lines=[billed("A", 120, "100.00")])
    assert result.outcome == "MISMATCH"
    assert found(result) == [
        ("MISMATCH", "QTY_VS_RECEIVED", 1), ("NEEDS_REVIEW", "checks_not_built", None),
    ]  # fmt: skip


def test_the_checks_that_do_not_exist_yet_all_have_words() -> None:
    assert "VENDOR_CONSISTENCY" not in engine.NOT_BUILT
    assert set(engine.NOT_BUILT) <= set(engine._IN_WORDS)
    assert run(not_built=list(engine.NOT_BUILT)).not_checked[: len(engine.NOT_BUILT)] == list(
        engine.NOT_BUILT
    )


# ---- VENDOR_CONSISTENCY ----

OURS, THEIRS = uid("our vendor"), uid("another vendor")


def vendors(po: UUID | None, grn: UUID | None, **more: Any) -> dict[str, Any]:
    return {
        "vendor_id": OURS,
        "order": order(ordered("A", 100, "100.00"), vendor_id=po),
        "receipts": [receipt("GRN-1", ("A", 100), vendor_id=grn)],
        **more,
    }


@pytest.mark.parametrize(
    ("po", "grn", "outcome", "named"),
    [
        (OURS, OURS, "MATCHED", None),
        (THEIRS, OURS, "MISMATCH", "Order PO-1 "),  # REL-01
        (OURS, THEIRS, "MISMATCH", "Receipt GRN-1 "),  # REL-13
        (THEIRS, THEIRS, "MISMATCH", "Order PO-1 and receipt GRN-1 aren't "),
        (None, OURS, "NEEDS_REVIEW", " order PO-1 "),
        (OURS, None, "NEEDS_REVIEW", " receipt GRN-1 "),
    ],
)
def test_every_document_must_be_from_the_same_vendor(
    po: UUID | None, grn: UUID | None, outcome: str, named: str | None
) -> None:
    result = run(**vendors(po, grn))
    assert result.outcome == outcome
    if named is None:
        assert result.reasons == []
        return
    [reason] = result.reasons
    assert reason.rule == "VENDOR_CONSISTENCY"
    assert reason.code == ("vendor_po_mismatch" if outcome == "MISMATCH" else "vendor_unknown")
    assert named in reason.sentence


def test_vendors_are_compared_only_when_the_invoices_vendor_is_confirmed() -> None:
    result = run(**vendors(THEIRS, THEIRS, vendor_confirmed=False))
    assert found(result) == [("NEEDS_REVIEW", "vendor_unconfirmed", None)]
    assert "VENDOR_CONSISTENCY" in result.not_checked
    assert "VENDOR_CONSISTENCY" not in run(**vendors(OURS, OURS)).not_checked
    assert "VENDOR_CONSISTENCY" in run(vendor_id=OURS, order=None, receipts=[]).not_checked


# ---- Results stored before vendors existed ----


def test_a_snapshot_of_version_1_gives_the_same_answer() -> None:
    old = case(vendor_confirmed=False, lines=[billed("A", 120, "100.00")]).model_dump(mode="json")
    for row in (old, old["order"], *old["receipts"]):
        del row["vendor_id"]  # as it was stored then
    for added in ("not_built", "printed", "charges", "unsure", "gst_rates", "state_codes",
                  "document_date", "copies"):  # fmt: skip
        del old[added]
    result = reconcile(ReconInput.model_validate(old), CONFIG, version="1")
    assert found(result) == [
        ("MISMATCH", "QTY_VS_RECEIVED", 1), ("NEEDS_REVIEW", "vendor_unconfirmed", None),
    ]  # fmt: skip
    assert set(result.not_checked) == {
        "LINE_ARITHMETIC", "TOTALS", "EXTRA_CHARGE", "GST_RATE", "GST_HEAD", "GSTIN_VALID",
        "VENDOR_CONSISTENCY", "CURRENCY", "UNIT", "DUPLICATE_HARD", "DUPLICATE_SOFT",
    }  # fmt: skip


OLD = json.loads((Path(__file__).parent / "old_results.json").read_text("utf-8"))


@pytest.mark.parametrize("old", OLD, ids=[f"{x['case']}-v{x['version']}-{n}"
                                          for n, x in enumerate(OLD)])  # fmt: skip
def test_the_results_of_older_versions_replay_exactly(old: dict[str, Any]) -> None:
    """Snapshots of dev sets, and what the code of those versions made of them at the time."""
    snapshot = ReconInput.model_validate(old["snapshot"])
    again = reconcile(snapshot, CONFIG, version=old["version"])
    assert again.model_dump(mode="json") == old["result"]


def test_line_order_does_not_change_the_result() -> None:
    lines = [billed("A", 120, "110.00", 1), billed("B", 5, "7.00", 2), billed("Z", 1, "1", 3)]
    po = [ordered("A", 120, "100.00"), ordered("B", 5, "7.00", 2), ordered("C", 1, "1", 3)]
    receipts = [receipt("GRN-1", ("A", 60)), receipt("GRN-2", ("A", 40), ("B", 5))]
    results = {
        run(lines=list(a), order=order(*b), receipts=list(c)).model_dump_json()
        for a in permutations(lines) for b in permutations(po) for c in permutations(receipts)
    }  # fmt: skip
    assert len(results) == 1


# ---- Limits come only from the policy ----


@pytest.mark.parametrize("name", POLICY)
def test_a_missing_setting_is_an_error(name: str) -> None:
    with pytest.raises(ValidationError):
        RuleConfig.model_validate({k: v for k, v in POLICY.items() if k != name})


@pytest.mark.parametrize("wrong", [1.0, 1, True, "-1", "NaN", "Infinity", "", None])
def test_a_limit_is_a_number_written_as_text(wrong: object) -> None:
    with pytest.raises(ValidationError):
        RuleConfig.model_validate({**POLICY, "price_abs": wrong})
    with pytest.raises(ValidationError):
        RuleConfig.model_validate({**POLICY, "surprise": "1"})


def test_two_policies_give_two_outcomes() -> None:
    lines = [billed("A", 100, "102.00")]
    wide = RuleConfig.model_validate({**POLICY, "price_pct": "2"})
    assert run(lines=lines).outcome == "MISMATCH"
    assert run(wide, lines=lines).outcome == "MATCHED_WITHIN_TOLERANCE"


def test_the_module_has_no_limit_no_clock_and_no_database() -> None:
    tree = ast.parse(inspect.getsource(engine))
    numbers = {
        node.value for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float)
    }  # fmt: skip
    assert numbers <= {0, 1, 2, 3, 100}  # positions, digits in a group, per cent
    imported = {
        name.name if isinstance(node, ast.Import) else node.module
        for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom)
        for name in node.names
    }  # fmt: skip
    assert imported <= {
        "re", "collections", "collections.abc", "datetime", "decimal", "typing", "uuid", "pydantic",
        "mizan.extraction",  # parse: the check digit of a GSTIN
        "mizan.reconciliation.invoice_numbers",
    }  # fmt: skip
    called = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert not called & {"today", "now", "utcnow"}


def test_a_snapshot_survives_being_stored() -> None:
    before = case(lines=[billed("A", "120.500", "100.10")], unchecked=["grand_total"])
    stored = before.model_dump(mode="json")
    assert stored["lines"][0]["unit_price"] == "100.10"  # text, never a JSON number
    after = ReconInput.model_validate(stored)
    assert after == before
    assert reconcile(after, CONFIG) == reconcile(before, CONFIG)


@pytest.mark.parametrize(
    ("value", "shown"),
    [("0", "0"), ("100.000", "100"), ("1234567.5", "12,34,567.5"), ("999", "999"),
     ("-1000", "-1,000"), ("1E+3", "1,000")],
)  # fmt: skip
def test_numbers_are_grouped_the_indian_way(value: str, shown: str) -> None:
    show: Callable[[Decimal], str] = engine.plain
    assert show(Decimal(value)) == shown


@pytest.mark.parametrize(
    ("value", "currency", "shown"),
    [("150000", "INR", "₹1,50,000.00"), ("0.1250", "INR", "₹0.125"), ("10", "USD", "USD 10.00"),
     ("10", None, "10.00")],
)  # fmt: skip
def test_money(value: str, currency: str | None, shown: str) -> None:
    assert engine.money(Decimal(value), currency) == shown
