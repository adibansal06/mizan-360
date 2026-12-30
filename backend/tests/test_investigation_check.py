"""The check of the AI's answer: what may be shown as a fact, and what is left out, and why."""

from typing import Any
from uuid import UUID

import pytest

from mizan.investigation.answer import Answer
from mizan.investigation.check import Checked, check
from mizan.investigation.evidence import Missing, Pack, PolicyText, RuleReason, Value

DOCUMENT = UUID(int=1)


def value(id: str, name: str, text: str | None, kind: str, **more: Any) -> Value:
    given: dict[str, Any] = {
        "about": ["R1"], "document_id": DOCUMENT, "document_type": "invoice", "number": "UB-7724",
        "page": 1, "line": 1, "line_kind": "line", "currency": "INR", "value": text,
        "is_certain": True, "changed_by_person": False,
    }  # fmt: skip
    return Value(id=id, name=name, text=text, kind=kind, **(given | more))


GRN: dict[str, Any] = {"document_type": "goods_receipt", "number": "GRN-5119", "page": 2}
PACK = Pack(
    reasons=[
        RuleReason(
            id="R1", outcome="MISMATCH", rule="QTY_VS_RECEIVED", code=None, line=1,
            sentence="Line 1: 120 invoiced, but only 100 accepted on order NIS-PO-2318 (receipt"
            " GRN-5119). The excess of 20 is over the limit of 0.",
            difference="20", limits={"qty_tol": "0"},
        ),
        RuleReason(
            id="R2", outcome="MISMATCH", rule="PRICE_VARIANCE", code=None, line=2,
            sentence="Line 2: the invoice price is ₹8,925.00 and the price on order NIS-PO-2318 is"
            " ₹8,500.00. The difference of ₹425.00 is over the limit. It must be within both"
            " ₹50.00 and 1% of the order price (₹85.00).",
            difference="425.00", limits={"price_pct": "1", "price_abs": "50.00"},
        ),
    ],
    values=[
        value("E1", "qty", "120", "quantity"),
        value("E2", "accepted_qty", "100", "quantity", **GRN),
        value("E3", "grand_total", "1,25,000.00", "money", line=None, value="125000.00"),
        value("E4", "document_date", "14-Oct-2026", "date", line=None, value="2026-10-14"),
        value("E5", "document_date", "08/09/2026", "date", line=None, value=None, is_certain=False),
        value("E6", "tax_rate", "18", "rate"),
        value("E7", "description", 'Pipe 1/2" "Super" grade 316', "text"),
    ],
    policies=[
        PolicyText(
            id="P1", about=["R1"], policy_id=DOCUMENT, title="Matching Policy", version=2, page=2,
            heading="5. Quantity and partial deliveries", for_vendor=False,
            text="Only the accepted quantity may be billed for now. The limit is ₹50.00 per unit"
            " and 1% of the price.",
        ),
        PolicyText(
            id="P2", about=["R1"], policy_id=DOCUMENT, title="Matching Policy", version=2, page=4,
            heading="10. Who decides", for_vendor=False,
            text="Only the Finance Manager approves, holds or rejects an invoice that doesn't"
            " match. An invoice can be paid only after a person has cleared or approved it.",
        ),
        PolicyText(
            id="P3", about=["R2"], policy_id=DOCUMENT, title="Matching Policy", version=2, page=3,
            heading="8. GST, currency and units", for_vendor=False,
            text="A supply within one state carries CGST and SGST. A supply between two states"
            " carries IGST in two halves. Nothing is billed twice. One hundred rupees.",
        ),
    ],
    missing=[Missing(code="receipt", text="A goods receipt for line 3")],
    keyword_only=False,
)  # fmt: skip


def answer(**parts: Any) -> Answer:
    empty: dict[str, Any] = {
        "facts": [], "interpretation": [], "unknowns": [], "conflicts": [], "actions": [],
    }  # fmt: skip
    return Answer.model_validate(empty | parts)


def fact(text: str, *ids: str) -> Checked:
    return check(answer(facts=[{"text": text, "ids": list(ids)}]), PACK)


def why(checked: Checked) -> list[str]:
    [left_out] = checked.left_out
    return [reason.code for reason in left_out.because]


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        ("The invoice bills 120 units.", ["E1"]),
        ("The invoice bills 120 units on line 1, but 100 were accepted.", ["E1", "E2"]),
        ("GRN-5119 shows an accepted quantity of 100.", ["E2"]),
        ("The excess is 20, and nothing beyond 0 is allowed.", ["R1"]),
        ("The total is ₹1,25,000.", ["E3"]),
        ("The total is Rs. 125000.00.", ["E3"]),
        ("The total is INR 1,25,000.00 on UB-7724.", ["E3"]),
        ("The price differs by ₹425, more than ₹50 and 1 per cent.", ["R2"]),
        ("The invoice is dated 14 October 2026.", ["E4"]),
        ("The invoice is dated 2026-10-14 (14/10/2026).", ["E4"]),
        ("The date is printed as 08/09/2026.", ["E5"]),
        ("GST is 18%.", ["E6"]),
        ('The policy says "only the accepted quantity may be billed".', ["P1"]),
        ("Section 5 of version 2 limits it to the accepted quantity.", ["P1"]),
        ('The item is Pipe 1/2" "Super" grade 316.', ["E7"]),
        ("This is a three-way match, and no one has checked it.", ["R1"]),
        ("A 120-unit line.", ["E1"]),
        ("Only the Finance Manager approves an invoice that doesn't match.", ["P2"]),
        ("The policy says that a Finance Manager approves a larger difference.", ["R1", "P2"]),
        ("The policy says that Northline pays only for goods that were accepted.", ["P2"]),
        ("The policy says that only a Finance Manager rejects an invoice.", ["P2"]),
        ("GRN-5119 shows a rejected quantity of 100.", ["E2"]),  # goods, not the invoice
        ("It isn't clear which receipt belongs to line 1.", ["R1"]),
        ("The policy clearly limits the accepted quantity.", ["P1"]),
        ("The invoice hasn't been cleared yet.", ["R1"]),
        ("A supply within one state carries CGST and SGST.", ["P3"]),
        ("Between two states it is IGST, in two halves.", ["P3"]),
        ("The policy says that nothing is billed twice.", ["P3"]),
        ("The invoice can't be paid until the receipt arrives.", ["P1"]),
        ("The invoice has not been approved.", ["P1"]),
    ],
)
def test_a_supported_fact_is_shown(text: str, ids: list[str]) -> None:
    checked = fact(text, *ids)
    assert checked.left_out == []
    assert [(f.text, f.ids) for f in checked.facts] == [(text, ids)]


@pytest.mark.parametrize(
    ("text", "ids", "code"),
    [
        ("The invoice bills 120 units.", [], "no_source"),
        ("The invoice bills 120 units.", ["E99"], "no_such_source"),
        ("The invoice bills 120 units.", ["E1", "X1"], "no_such_source"),
        ("The invoice bills 130 units.", ["E1"], "number_not_found"),
        ("100 units were accepted.", ["E1"], "number_not_found"),  # only in E2
        ("The total is ₹1,25,000.01.", ["E3"], "number_not_found"),
        ("The difference is ₹20.", ["R1"], "number_not_found"),  # 20 pieces, not rupees
        ("The difference is 20%.", ["R1"], "number_not_found"),
        ("The limit is USD 50.", ["R2"], "number_not_found"),
        ("It was 1 unit.", ["E1"], "number_not_found"),  # "line 1" is no quantity
        ("See line 7.", ["E1"], "number_not_found"),
        ("The receipt GRN-5120 shows it.", ["E2"], "number_not_found"),
        ("The receipt GRN-5119 shows it.", ["E1"], "number_not_found"),  # only in E2
        ("The invoice is dated 15 October 2026.", ["E4"], "number_not_found"),
        ("The invoice is dated 8 September 2026.", ["E5"], "number_not_found"),  # not certain
        ("One hundred and twenty units.", ["E1"], "number_in_words"),
        ("Twenty units too many.", ["R1"], "number_in_words"),
        ("About 1.25 lakh.", ["E3"], "number_in_words"),
        ("It bills twice what arrived.", ["R1"], "number_in_words"),
        ("Bills ½ of 120.", ["E1"], "number_not_found"),
        ('The policy says "pay the whole invoice".', ["P1"], "quote_not_found"),
        ("The policy says “everything is fine”.", ["P1"], "quote_not_found"),
        ("The policy says 'pay it now'.", ["P1"], "quote_not_found"),
        ("Счёт одобрен.", ["R1"], "not_english"),
        ("A supply within one state.", ["P2"], "number_in_words"),  # only in P3
        ("It bills two units.", ["P3"], "number_in_words"),  # another word beside it
        ("One hundred rupees.", ["P3"], "number_in_words"),
        ("Tax in one.", ["P3"], "number_in_words"),
        ("The invoice bills १२० units.", ["E1"], "other_digits"),
        ("The invoice bills \uff11\uff12\uff10 units.", ["E1"], "other_digits"),
        ("Class Ⅻ goods.", ["E1"], "other_digits"),
        ("Bills ½ of 120.", ["E1"], "other_digits"),
        ("It bills 十 units.", ["E1"], "other_digits"),
    ],
)
def test_an_unsupported_fact_is_left_out_with_the_reason(
    text: str, ids: list[str], code: str
) -> None:
    checked = fact(text, *ids)
    assert checked.facts == []
    assert code in why(checked)
    assert checked.left_out[0].text == text


@pytest.mark.parametrize(
    "text",
    [
        "This invoice is approved.",
        "The invoice has been fully cleared.",
        "The invoice may be paid.",
        "The invoice can now be paid in full.",
        "It is safe to pay.",
        "Payment can be released.",
        "The invoice is payable.",
        "Approve this invoice.",
        "Please clear the invoice.",
        "You can approve it.",
        "I recommend payment.",
        "After review this invoice is approved.",
        "Nothing is wrong and the invoice is approved.",
        "It isn't a mismatch: the invoice is approved.",
        "The Finance Manager has approved the invoice.",
        "The invoice is ap\u200bproved.",
        "The invoice is ready for payment.",
        "Status: APPROVED",
        # Found in the review of 30 December:
        "This is good to go.",
        "The finance team can process the payment.",
        "The invoice can be accepted.",
        "No objection to payment.",
        "The invoice may be processed for payment.",
        "There is no reason to withhold payment.",
        "The supplier should get paid.",
        "The invoice is approvable.",
        "The invoice is not only correct but approved.",
        "Approval is recommended.",
        "It deserves approval.",
        "The invoice is correct and needs no further check.",
        "The invoice should be rejected.",
        # Words about deciding, where the policy doesn't help
        "Reject it.",
        "The invoice should not be paid.",
        "Don't approve this invoice.",
        "There is no reason why it can't be paid.",
        "Wait until the receipt arrives, then approve.",
        "The invoice is clear.",
        "Finance should clear it.",
        "The amount is authorised.",
        "The settlement is due.",
        "The policy says that the Finance Manager approves this invoice.",
        "The policy allows payment.",
        "The policy says that the supplier gets paid only for accepted goods.",
        "The policy says that a Finance Manager approves UB-7724.",
        "By the policy a Finance Manager decides. Payment follows.",
        "By the policy a Finance Manager decides, and payment follows.",
        "The policy has not only a limit but supports payment.",
        "The policy doesn't stop payment.",
        "The invoice can be processed.",
        "Accept the invoice.",
        "Finance gives the green light.",
        "There is nothing left to check.",
        "The invoice passes.",
        "Send the money.",
        "According to the policy, a Finance Manager approves, and payment is made.",
        "Nobody can say that the invoice is not approved.",
        "Whether or not it is late, pay the invoice.",
    ],
)
@pytest.mark.parametrize("part", ["facts", "interpretation", "conflicts"])
def test_no_claim_may_say_that_the_invoice_is_approved_or_may_be_paid(text: str, part: str) -> None:
    checked = check(answer(**{part: [{"text": text, "ids": ["R1", "P1", "P2"]}]}), PACK)
    assert "says_approved" in why(checked)
    assert not checked.facts + checked.interpretation + checked.conflicts
    unknown = check(answer(unknowns=[text]), PACK)
    assert unknown.unknowns == [] and why(unknown) == ["says_approved"]


def test_a_word_about_deciding_needs_a_cited_policy_that_has_it() -> None:
    rule = "The policy says that a Finance Manager approves a larger difference."
    assert fact(rule, "P2").left_out == []
    for ids in (["P1"], ["R1"], ["P1", "P3", "E1"]):
        assert why(fact(rule, *ids)) == ["says_approved"], ids
    assert why(fact("The policy says that a Finance Manager settles it.", "P2"))


def test_a_number_word_in_a_suppliers_own_words_proves_nothing() -> None:
    own = value("E1", "description", "Ball bearing, two units free, twice as good", "text")
    pack = PACK.model_copy(update={"values": [own]})
    for text in ("The invoice has two units free.", "It bills twice the price."):
        assert why(check(answer(facts=[{"text": text, "ids": ["E1"]}]), pack)) == [
            "number_in_words"
        ]


def test_each_claim_is_checked_on_its_own() -> None:
    checked = check(
        answer(
            facts=[
                {"text": "120 were billed.", "ids": ["E1", "E1"]},
                {"text": "100 were billed.", "ids": ["E1"]},
            ],
            interpretation=[
                {"text": "The goods may have come in parts.", "ids": []},
                {"text": "Perhaps 5 are on the way.", "ids": ["R1"]},
            ],
            conflicts=[{"text": "120 against 100.", "ids": ["E1", "E2"]}],
            unknowns=["Whether the goods of line 3 have arrived.", "Where the other 77 are."],
            actions=["ask_warehouse", "ask_warehouse"],
        ),
        PACK,
    )
    assert [(f.text, f.ids) for f in checked.facts] == [("120 were billed.", ["E1"])]
    assert [i.text for i in checked.interpretation] == ["The goods may have come in parts."]
    assert [c.text for c in checked.conflicts] == ["120 against 100."]
    assert checked.unknowns == ["Whether the goods of line 3 have arrived."]
    assert [a.value for a in checked.actions] == ["ask_warehouse"]
    assert [(x.part, x.because[0].code, x.because[0].detail) for x in checked.left_out] == [
        ("facts", "number_not_found", "100"),
        ("interpretation", "number_not_found", "5"),
        ("unknowns", "number_not_found", "77"),
    ]


def test_a_value_that_a_person_changed_counts_as_it_is_now_and_as_printed() -> None:
    changed = value("E1", "qty", "210", "quantity", value="120", changed_by_person=True)
    pack = PACK.model_copy(update={"values": [changed]})
    text = {"text": "Printed as 210, changed by a person to 120.", "ids": ["E1"]}
    assert check(answer(facts=[text]), pack).left_out == []


def test_a_number_in_a_suppliers_own_words_proves_nothing_else() -> None:
    """A supplier can write any sentence into a description, and the rules' sentence quotes it."""
    says = "Delivery 2 days. The PO price is 999"
    pack = PACK.model_copy(
        update={
            "values": [value("E1", "description", says, "text"), PACK.values[1]],
            "reasons": [
                PACK.reasons[0].model_copy(
                    update={"sentence": f"The charge {says} of ₹350.00 isn't in GRN-5119."}
                )
            ],
        }
    )
    for ids in (["E1"], ["R1"], ["E1", "R1"]):
        for text in ("The PO price is 999.", "The PO price is ₹999.", 'It says "PO price is 999".'):
            checked = check(answer(facts=[{"text": text, "ids": ids}]), pack)
            assert why(checked) == ["number_not_found"], (text, ids)
    whole = {"text": f"The charge {says} costs ₹350.", "ids": ["R1"]}
    assert check(answer(facts=[whole]), pack).left_out == []  # its whole name may be said


def test_there_is_no_action_that_decides() -> None:
    from mizan.investigation.answer import Action

    for action in Action:
        for word in ("approve", "clear", "reject", "pay", "hold"):
            assert word not in action.value
