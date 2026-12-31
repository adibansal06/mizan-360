"""What the AI may write in an answer: places, and the plain words between them."""

import pytest

from mizan.ask.blocks import Block, Place, Result, name, number, place
from mizan.ask.check import Sentence, check, check_question


def result(*blocks: Block) -> Result:
    return Result(said="x", found="x", blocks=blocks)


INVOICE = Block(
    id="I1", kind="invoice", is_opened=True,
    places={
        "": number("UB-7724"), "vendor": name("Kalpanik Fasteners Pvt. Ltd."),
        "total": place("a total of ₹56,817.00"), "step": place("needs a decision"),
        "reason1": place("Line 1: 120 billed, but only 100 accepted.", compares=True),
        "L1.billed": place("120 billed"), "L1.accepted": place("100 accepted"),
    },
)  # fmt: skip
OTHER = Block(
    id="I2",
    kind="invoice",
    places={"": number("KF/2627/0588"), "vendor": name("{I1.total}"), "total": name("<b>9</b>")},
)
ANALYSIS = Block(
    id="A1", kind="analysis",
    places={
        "": place("these numbers"), "value": place("9 invoices"),
        "top1": place("Kalpanik Fasteners Pvt. Ltd. with 6 of 9 invoices stopped", compares=True),
        "change": place("2 more than the 4 in the month before (50%)", compares=True),
    },
)  # fmt: skip
POLICY = Block(
    id="P1", kind="policy", heading="5. Quantity",
    places={"": place("Matching Policy v2, section 5")},
    text="5. Quantity\nPay only for the quantity accepted. A difference of up to 2% is allowed. A"
    " Finance Manager may approve more.",
)  # fmt: skip
ALL = [result(INVOICE, OTHER), result(ANALYSIS), result(POLICY)]


def said(text: str, *ids: str) -> str | None:
    """What the person sees, or null if the sentence is left out."""
    checked = check([Sentence(text=text, ids=list(ids))], ALL)
    assert len(checked.sentences) + len(checked.left_out) == 1
    return checked.sentences[0].text if checked.sentences else None


def why(text: str, *ids: str) -> set[str]:
    checked = check([Sentence(text=text, ids=list(ids))], ALL)
    return {because.code for each in checked.left_out for because in each.because}


def test_code_fills_in_the_number_with_its_label() -> None:
    assert said("{I1} has {I1.L1.billed}, but {I1.L1.accepted}.") == (
        "UB-7724 has 120 billed, but 100 accepted."
    )


@pytest.mark.parametrize(
    "text",
    [
        "{I1} has 100 billed, but 120 accepted.",
        "{I1} has {I1.L1.accepted} of the 120 billed.",
        "{I1} has 100 {I1.L1.billed}.",
        "{I1.L1.billed.100}",
        "{100 billed}, {120 accepted}",
        "{I1.L1.billed}{I1.L1.accepted",
    ],
)
def test_a_label_cannot_be_swapped(text: str) -> None:
    assert said(text, "I1") is None


def test_the_sources_are_the_ids_and_the_places() -> None:
    checked = check([Sentence(text="{I1} {I1.step}, see {P1}.", ids=["A1", "I1"])], ALL)
    assert checked.sentences[0].sources == ["I1", "P1", "A1"]


# ---- 1. No source ----


def test_a_sentence_needs_a_source() -> None:
    assert why("Everything looks fine.") == {"no_source"}
    assert said("This invoice waits for a person.", "I1") is not None


@pytest.mark.parametrize(
    ("text", "ids"),
    [("{I9} is on hold.", []), ("{I1.gstin} is there.", []), ("It waits.", ["I9"]),
     ("It waits.", ["R1"]), ("{i1} waits.", []), ("It waits {", ["I1"])],
)  # fmt: skip
def test_a_source_must_exist(text: str, ids: list[str]) -> None:
    assert "no_such_source" in why(text, *ids)


# ---- 2. Numbers, dates and names stand only in places ----


@pytest.mark.parametrize(
    "text",
    [
        "{I1} has 3 problems.", "{I1} has three problems.", "Both of them wait.",
        "One invoice waits.", "Half of them wait.", "It waits since the 3rd.", "It costs ₹ a lot.",
        "It has a dozen lines.", "It came in December.", "It came on Monday.",
        "It came yesterday.", "It came last month.", "It has \uff13 lines.", "It has Ⅻ lines.",
        "It is twenty percent.", "It costs two lakh.", "The second line is wrong.",
    ],
)  # fmt: skip
def test_no_number_and_no_date(text: str) -> None:
    assert "number" in why(text, "I1")


@pytest.mark.parametrize(
    "text",
    [
        "Kalpanik has a problem.", "The invoice of Kalpanik Fasteners waits.",
        "It is from kalpanik fasteners.", "It waits for Meera.", "Udaharan sent nothing here.",
        "It is order PO.",
    ],
)  # fmt: skip
def test_no_name_outside_a_place(text: str) -> None:
    asked = ["udaharan"]
    checked = check([Sentence(text=text, ids=["I1"])], ALL, asked)
    if "PO" in text:  # a word of ours, and no name
        assert checked.sentences
    else:
        assert "name" in {b.code for left in checked.left_out for b in left.because}


def test_our_own_words_may_have_a_capital() -> None:
    assert said("A Finance Manager looks at {I1} in Mizan.") is not None


def test_only_english_can_be_checked() -> None:
    assert "not_english" in why("{I1} ist geprüft.")
    assert "not_english" in why("{I1} स्वीकृत है.")


# ---- 3. Comparisons are made by code ----


@pytest.mark.parametrize(
    "text",
    [
        "{I1} has more billed.", "{I1} is higher.", "{I1.vendor} causes the most problems.",
        "The number rose.", "It is twice the order.", "{I1.total} is less.",
        "It is the largest.", "It is above the order.", "{A1.value}, fewer than before.",
        "It increased.", "It is the worst.", "It is the top supplier.",
    ],
)  # fmt: skip
def test_the_ai_never_compares(text: str) -> None:
    assert why(text, "A1") & {"comparison", "number"}


def test_a_comparison_by_code_can_be_retold() -> None:
    assert said("The most problems come from {A1.top1}.")
    assert said("There are more now: {A1.change}.")
    assert said("More was billed than accepted: {I1.reason1}.") == (
        "More was billed than accepted: Line 1: 120 billed, but only 100 accepted."
    )


def test_a_comparison_is_not_turned_round() -> None:
    assert why("The fewest problems come from {A1.top1}.") == {"comparison"}
    assert why("There are fewer now: {A1.change}.") == {"comparison"}
    assert why("The number fell: {A1.change}.") == {"comparison"}


# ---- 4. Nobody decided, sent or changed anything ----


@pytest.mark.parametrize(
    "text",
    [
        "{I1} is approved.", "{I1} has not been approved yet.", "{I1} was never rejected.",
        "{I1} can be paid.", "Please clear it: {I1}.", "{I1} was cleared.",
        "It is good to go: {I1}.", "Payment of {I1} is next.", "Nobody has rejected {I1}.",
    ],
)  # fmt: skip
def test_no_word_about_deciding(text: str) -> None:
    assert "decision" in why(text)


@pytest.mark.parametrize(
    "text",
    [
        "I drafted an email about {I1}.", "The email about {I1} was sent.",
        "{I1} was changed.", "I have saved it: {I1}.", "The email isn't sent: {I1}.",
        "Your draft about {I1} waits.", "I emailed them about {I1}.", "I have updated {I1}.",
    ],
)  # fmt: skip
def test_no_word_about_something_done(text: str) -> None:
    assert "done" in why(text)


# ---- A sentence about nothing but policies ----


def test_a_policy_can_be_quoted_with_its_numbers() -> None:
    assert said("The policy allows a difference of up to 2%.", "P1")
    assert said("The policy says that only a Finance Manager may approve more.", "P1")
    assert why("The policy allows a difference of up to 5%.", "P1") == {"number"}
    assert why("This invoice is approved.", "P1") == {"decision"}
    assert "done" in why("The email has been sent.", "P1")


def test_an_invoice_beside_the_policy_ends_the_exception() -> None:
    assert "number" in why("{I1} may differ by up to 2%.", "P1")
    assert "decision" in why("A Finance Manager may approve {I1}.", "P1")


# ---- Filling in ----


def test_a_value_is_filled_in_once_and_stays_what_it_is() -> None:
    assert said("{I2} is from {I2.vendor}.") == "KF/2627/0588 is from {I1.total}."
    assert said("{I2} shows {I2.total}.") == "KF/2627/0588 shows <b>9</b>."


def test_a_sentence_starts_with_a_capital_and_ends_with_a_stop() -> None:
    assert said("{I1.total} is on it") == "A total of ₹56,817.00 is on it."
    lower = Block(id="I1", kind="invoice", places={"": number("inv-1")})
    checked = check([Sentence(text="{I1} waits.", ids=[])], [result(lower)])
    assert checked.sentences[0].text == "inv-1 waits."


def test_two_sentences_in_one_are_checked_apart() -> None:
    checked = check([Sentence(text="{I1} waits. It is approved. {I2} waits.", ids=[])], ALL)
    assert [each.text for each in checked.sentences] == ["UB-7724 waits.", "KF/2627/0588 waits."]
    assert [each.text for each in checked.left_out] == ["It is approved."]


def test_at_most_six_sentences() -> None:
    checked = check([Sentence(text="{I1} waits.", ids=[])] * 8, ALL)
    assert len(checked.sentences) == 6
    assert [b.code for left in checked.left_out for b in left.because] == ["too_many"] * 2


# ---- Asking back ----


def test_the_question_and_its_choices_are_filled_in_too() -> None:
    asked = check_question(
        "Which invoice do you mean?", ["{I1}", "{I2}", "The most invoices", "Approve {I1}",
                                       "Invoice 12"], ALL)  # fmt: skip
    assert asked.question == "Which invoice do you mean?"
    assert asked.choices == ["UB-7724", "KF/2627/0588", "The most invoices"]
    assert check_question("Shall I pay 100?", [], ALL).question == "Which one do you mean?"


def test_a_place_is_never_made_of_two_values() -> None:
    places = {"": Place(words="{", is_name=True), "x": Place(words="I1.x}", is_name=True)}
    odd = Block(id="I1", kind="invoice", places=places)
    checked = check([Sentence(text="{I1}{I1.x}", ids=[])], [result(odd)])
    assert checked.sentences[0].text == "{I1.x}."
