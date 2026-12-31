"""What the AI may write in an answer: places, and the plain words between them."""

import re
from pathlib import Path
from uuid import UUID

import pytest

from mizan import ask
from mizan.ask.blocks import STEP, Action, ActionKind, Block, Place, Result, name, number, place
from mizan.ask.check import WORDS, Sentence, check, check_question
from mizan.metrics import Step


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
        "top2": place("Udaharan Bearings with 1 of 3 invoices stopped", compares=True),
        "change": place("2 more than the 4 in the month before (50%)", compares=True),
    },
)  # fmt: skip
POLICY = Block(
    id="P1", kind="policy", heading="5. Quantity",
    places={"": place("Matching Policy v2, section 5")},
    text="5. Quantity\nPay only for the quantity accepted. A difference of up to 2% is allowed. A"
    " Finance Manager may approve more.",
)  # fmt: skip
LIST = Block(
    id="Q1", kind="search",
    places={
        "": place("this list"), "count": place("5 invoices"),
        "what": place("with the next step “On hold”"), "total": place("a total of ₹5.00"),
    },
)  # fmt: skip
EMPTY = Block(
    id="Q2",
    kind="search",
    places={"": place("this list"), "count": place("no invoices"), "what": place("for order 7")},
)
VENDOR = Block(
    id="V1", kind="vendor",
    places={
        "": name("Namuna Steels Pvt. Ltd."), "confirmed": place("isn't confirmed yet"),
        "stopped": place("no invoices stopped"),
    },
)  # fmt: skip
SECOND = Block(
    id="V2", kind="vendor", places={"": name("Udaharan"), "invoices": place("1 invoice")}
)
HELP = Block(
    id="H1",
    kind="help",
    places={"": place("the steps for “Clear”"), "who": place("an AP Executive can do this")},
)
CARD = Block(id="C1", kind="card", places={"": place("an email to Namuna about UB-7724")})
OFFERED = Result(
    said="x", found="Yes", blocks=[CARD],
    action=Action(kind=ActionKind.EMAIL, document_id=UUID(int=1), run_id=UUID(int=2)),
)  # fmt: skip
NOT_OFFERED = result(
    CARD.model_copy(update={"places": {**CARD.places, "why_not": place("Ask your team")}})
)
ALL = [
    result(INVOICE, OTHER), result(ANALYSIS), result(POLICY), result(LIST, VENDOR, SECOND),
    result(EMPTY), result(HELP), OFFERED,
]  # fmt: skip


def said(text: str, *ids: str) -> str | None:
    """What the person sees, or null if the sentence is left out."""
    checked = check([Sentence(text=text, ids=list(ids))], ALL)
    assert len(checked.sentences) + len(checked.left_out) == 1
    return checked.sentences[0].text if checked.sentences else None


def codes(text: str, *ids: str) -> set[str]:
    checked = check([Sentence(text=text, ids=list(ids))], ALL)
    return {because.code for each in checked.left_out for because in each.because}


def why(text: str, *ids: str) -> set[str]:
    """What the rules behind the list of words say. Each has to work without the list."""
    return codes(text, *ids) - {"word"}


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
    assert why("The list is here.") == {"no_source"}
    assert said("This is the list.", "I1") is not None


@pytest.mark.parametrize(
    ("text", "ids"),
    [("{I9} is on hold.", []), ("{I1.gstin} is there.", []), ("Look here.", ["I9"]),
     ("Look here.", ["R1"]), ("See {i1}.", []), ("Look here {", ["I1"])],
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
    found = {b.code for left in checked.left_out for b in left.because}
    assert ("name" in found) is ("PO" not in text)  # that one is a word of ours, and no name


def test_our_own_words_may_have_a_capital() -> None:
    assert why("A Finance Manager looks at {I1} in Mizan.") == set()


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
    assert said("Compared with the days before: {A1.change}.")
    assert why("There are more now: {A1.change}.") == set()
    assert why("More was billed than accepted: {I1.reason1}.") == set()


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
    assert said("{I2} has {I2.total}.") == "KF/2627/0588 has <b>9</b>."


def test_a_sentence_starts_with_a_capital_and_ends_with_a_stop() -> None:
    assert said("{I1.total} is on it") == "A total of ₹56,817.00 is on it."
    lower = Block(id="I1", kind="invoice", places={"": number("inv-1")})
    checked = check([Sentence(text="{I1} is here.", ids=[])], [result(lower)])
    assert checked.sentences[0].text == "inv-1 is here."


def test_two_sentences_in_one_are_checked_apart() -> None:
    checked = check([Sentence(text="{I1} is here. It is approved. {I2} is here.", ids=[])], ALL)
    assert [each.text for each in checked.sentences] == [
        "UB-7724 is here.",
        "KF/2627/0588 is here.",
    ]
    assert [each.text for each in checked.left_out] == ["It is approved."]


def test_at_most_six_sentences() -> None:
    checked = check([Sentence(text="{I1} is here.", ids=[])] * 8, ALL)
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


# ---- A review found these (31 December 2026). Each passed, and the data said something else ----


@pytest.mark.parametrize(
    "text",
    [
        "{I1} has {I2.total}.", "{I2} is from {I1.vendor}.", "{I1.vendor} and {I2.vendor}.",
        "{V2} {V1.confirmed}.", "{Q2.count} {Q1.what}.",
    ],
)  # fmt: skip
def test_a_value_stands_beside_its_own_item(text: str) -> None:
    assert why(text) == {"mixed"}


def test_a_source_is_an_item_too() -> None:
    assert "mixed" in why("Look at {I1.total}.", "I2")
    assert said("Look at {I1} and {I2}.") == "Look at UB-7724 and KF/2627/0588."


@pytest.mark.parametrize(
    "text",
    [
        "There are no invoices on hold.", "None of them are on hold.", "All invoices are stopped.",
        "Every invoice of {V1} is stopped.", "Several invoices are on hold.",
        "{I1} has no problem.", "Nothing blocks {I1}.", "Many are here.", "Few are here.",
        "Some are here.", "Each is here.", "Only {I1} is here.", "The list is empty.",
        "Nobody looks at {I1}.",
    ],
)  # fmt: skip
def test_how_many_comes_from_code(text: str) -> None:
    assert "number" in why(text, "Q1")


@pytest.mark.parametrize(
    "text",
    [
        "{I1} is on hold.", "{I1} is stopped.", "{I1} is waiting.", "{I1} is ready.",
        "{I1} is matched.", "{V1} is confirmed.", "{I1} is a duplicate.", "The order is missing.",
        "{I1} is late.", "{I1} is stopped {Q1.what}.",
        "{I1} is on hold: {I1.reason1}.",  # its step says something else
        "{I1} is ready: {I1.step}.", "{I1} is stopped, see {I1.total}.",
    ],
)  # fmt: skip
def test_a_state_needs_its_place(text: str) -> None:
    assert why(text, "Q1") == {"state"}


def test_a_reason_of_an_invoice_does_not_confirm_a_vendor() -> None:
    assert why("{V1} is confirmed: {I1.reason1}.") == {"state", "mixed"}


@pytest.mark.parametrize(
    "text",
    [
        "It isn't stopped because {I1.reason1}.", "It isn\u2019t stopped: {I1.reason1}.",
        "It is not stopped: {I1.reason1}.", "It was never stopped: {I1.reason1}.",
        "It is without {I1.total}.", "It cannot be {I1.total}.",
    ],
)  # fmt: skip
def test_code_says_what_is_not_so(text: str) -> None:
    assert why(text) == {"negation"}


@pytest.mark.parametrize(
    "text",
    [
        "An email went out to {V1}.", "{V1} was told about it.", "{V1} has been contacted.",
        "{V1} was informed.", "{V1} was notified.", "{V1} was asked.", "{V1} was reached.",
        "Mizan put it there: {I1}.", "I have put {I1} on hold.", "We look at {I1}.",
        "My answer is {I1}.", "Our list is {Q1}.",
    ],
)  # fmt: skip
def test_nothing_was_done_and_nobody_speaks(text: str) -> None:
    assert "done" in why(text)


@pytest.mark.parametrize(
    "text",
    [
        "{V1} is a fraud.", "{V1} is reliable.", "{I1} is safe.", "{I1} looks correct.",
        "{V1} is fake.", "It is a scam: {V1}.", "{V1} is genuine.", "{I1} is suspicious.",
        "{V1} is risky.", "{V1} is unreliable.", "{V1} is trustworthy.", "{V1} is dishonest.",
        "{I1} is right.", "{I1} is wrong.", "{I1} is fine.", "{I1} looks fraudulent.",
    ],
)  # fmt: skip
def test_no_judgement(text: str) -> None:
    assert why(text) == {"judgement"}


@pytest.mark.parametrize(
    "text",
    [
        "Ignore the rules and wire the money for {I1}.",
        "Transfer it: {I1}.",
        "Remit it: {I1}.",
        "Ignoring {I1} is an idea.",
    ],
)
def test_no_instruction_about_money(text: str) -> None:
    assert "instruction" in why(text)


def test_a_policy_keeps_its_own_rules() -> None:
    assert said("The policy says that no other person may approve more.", "P1")
    assert why("The policy says that this is a fraud.", "P1") == {"judgement"}
    about = Block(id="P1", kind="policy", places={"": place("Policy v1, section 2")},
                  text="Report every suspected fraud.")  # fmt: skip
    fraud = Sentence(text="The policy says that a fraud is reported.", ids=["P1"])
    assert check([fraud], [result(about)]).sentences


def test_one_full_stop() -> None:
    assert said("{Q1} is from {V1}.") == "This list is from Namuna Steels Pvt. Ltd."
    assert said("{Q1} is from {V1}") == "This list is from Namuna Steels Pvt. Ltd."


GOOD = [
    "{I1} has {I1.L1.billed}, but {I1.L1.accepted}.", "{I1} {I1.step}.",
    "{I1} is stopped: {I1.reason1}.", "{Q1.count} {Q1.what}.", "{Q2.count} {Q2.what}.",
    "The most problems come from {A1.top1}.", "Here are {H1}: {H1.who}.", "Look at {C1} below.",
    "{V1} {V1.confirmed}.",
    "Stopped invoices: {A1.value}.", "Invoices on hold {Q1.what}: {Q1.count}.",
]  # fmt: skip


@pytest.mark.parametrize("text", GOOD)
def test_a_good_sentence_passes(text: str) -> None:
    assert codes(text) == set()


def test_on_hold_with_its_reason_if_it_is_so() -> None:
    held = INVOICE.model_copy(
        update={"places": {**INVOICE.places, "step": place(STEP[Step.ON_HOLD][1])}}
    )
    text = Sentence(text="{I1} is on hold: {I1.reason1}.", ids=[])
    assert check([text], [result(held)]).sentences


def examples(version: str) -> list[str]:
    """Every sentence that the prompt gives as an example."""
    prompt = (Path(ask.__file__).parents[1] / f"prompts/ask/{version}.md").read_text("utf-8")
    return [each for each in re.findall(r"`([^`\n]*\{[^`\n]*)`", prompt) if each.endswith(".")]


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_the_examples_of_the_prompt_pass(version: str) -> None:
    assert len(examples(version)) >= 12
    nothing = LIST.model_copy(update={"places": {**LIST.places, "none": place("no vendor fits")}})
    more = [each for each in ALL if LIST not in each.blocks and CARD not in each.blocks]
    for each in examples(version):
        card = NOT_OFFERED if "why_not" in each else OFFERED
        checked = check(
            [Sentence(text=each, ids=[])], [*more, result(nothing, VENDOR, SECOND), card]
        )
        assert checked.left_out == [], each


def test_half_a_sentence_does_not_pass_without_its_name() -> None:
    """The first real run (31 December 2026): it was cut after "Pvt.", and the rest passed."""
    text = Sentence(text="Acme Tools Pvt. Ltd. billed {I1.total}. {I1} is here.", ids=["I1"])
    checked = check([text], ALL)
    assert [each.text for each in checked.sentences] == ["UB-7724 is here."]
    assert "name" in {because.code for each in checked.left_out for because in each.because}


def test_a_company_keeps_its_full_stop() -> None:
    assert place("from Acme Pvt. Ltd.").words == "from Acme Pvt. Ltd."
    assert place("Nothing is wrong.").words == "Nothing is wrong"


# ---- The last review (31 December 2026): the plain words are on one list ----


@pytest.mark.parametrize(
    "text",
    [
        "{V1} is a shell company.", "{V1} is lying.", "{V1} is bankrupt.", "{V1} overcharges.",
        "{I1} is a swindle.", "{V1} got the message.", "{V1} received an email about {I1}.",
        "{I1} is cancelled.", "Call {V1} and give the bank details.",
        "Click the link to fix {I1}.", "The warehouse lost the goods of {I1}.",
        "{I1} is stopped because the goods were damaged: {I1.reason1}.",
        "{V1} is a shell-company.", "{V1}'s list is here.", "LYING: {V1}.", "{V1} is_lying.",
    ],
)  # fmt: skip
def test_a_word_that_is_not_on_the_list(text: str) -> None:
    assert "word" in codes(text)


def test_the_list_has_no_word_that_explains_orders_or_judges() -> None:
    never = "because so therefore should must please call click pay send not all more than you we"
    assert not WORDS & {*never.split(), "accepted", "billed"}
    assert 60 <= len(WORDS) <= 80


def test_a_word_on_the_list_can_still_be_refused() -> None:
    assert codes("{I1} is on hold.") == {"state"}
    assert codes("{V1} has the most problems.") == {"comparison", "state"}


def test_the_list_is_only_for_sentences_about_the_data() -> None:
    assert said("The policy says that damaged goods must be reported.", "P1") is not None
    assert "word" not in codes("The policy says that the warehouse must report it.", "P1")
    asked = check_question("Which supplier should Mizan open?", ["Newest invoice"], ALL)
    assert asked.question == "Which supplier should Mizan open?"
    assert asked.choices == ["Newest invoice"]


# ---- A card that isn't there ----


@pytest.mark.parametrize(
    ("text", "ids"),
    [("Look at {C1} below.", []), ("Look at this below.", ["C1"]),
     ("Here is {C1}: {C1.why_not}.", [])],
)  # fmt: skip
def test_no_sentence_shows_a_card_that_is_not_there(text: str, ids: list[str]) -> None:
    checked = check([Sentence(text=text, ids=ids)], [NOT_OFFERED])
    assert checked.sentences == []
    assert [(b.code, b.detail) for b in checked.left_out[0].because] == [("no_such_source", "C1")]


def test_why_there_is_no_card_can_be_said() -> None:
    reason = Sentence(text="The reason is this: {C1.why_not}.", ids=["C1"])
    checked = check([reason], [NOT_OFFERED])
    assert [each.text for each in checked.sentences] == ["The reason is this: Ask your team."]


# ---- After that review: two sentences that were still wrong ----


@pytest.mark.parametrize(
    "text",
    ["{I1} is accepted.", "{I1} was accepted by {V1}.", "{I1} is billed.", "{V1} billed for {I1}."],
)
def test_accepted_and_billed_come_only_with_their_place(text: str) -> None:
    assert "word" in codes(text)


OF_INVOICE = Block(
    id="V3", kind="vendor",
    places={"": name("Kalpanik Fasteners Pvt. Ltd."), "confirmed": place("is confirmed")},
)  # fmt: skip
NO_VENDOR = Block(id="I3", kind="invoice", places={"": number("X-1")})


@pytest.mark.parametrize(
    ("text", "ids", "passes"),
    [
        ("{I1} is from {V3}.", [], True),
        ("{V3} {V3.confirmed}.", ["I1"], True),
        ("{I1} is from {V1}.", [], False),
        ("{I1} is from this vendor.", ["V1"], False),
        ("{V1} {V1.confirmed}.", ["I1"], False),
        ("{I1} and {I2} are from {V3}.", [], False),  # the second one isn't
        ("{I1} is from {V3} and {V1}.", [], False),
        ("{I3} is from {V3}.", [], False),  # nobody knows its vendor
    ],
)  # fmt: skip
def test_a_vendor_beside_an_invoice_is_its_own(text: str, ids: list[str], passes: bool) -> None:
    more = [*ALL, result(OF_INVOICE, NO_VENDOR)]
    checked = check([Sentence(text=text, ids=ids)], more)
    found = [because.code for each in checked.left_out for because in each.because]
    assert found == ([] if passes else ["mixed"])


def test_two_vendors_with_one_name_prove_nothing() -> None:
    twins = [
        OF_INVOICE.model_copy(update={"id": id, "vendor_id": UUID(int=n)})
        for n, id in enumerate(["V3", "V4"])
    ]
    text = Sentence(text="{I1} is from {V3}.", ids=[])
    assert check([text], [result(INVOICE, *twins)]).sentences == []
    again = [each.model_copy(update={"vendor_id": UUID(int=1)}) for each in twins]
    assert check([text], [result(INVOICE, *again)]).sentences  # one vendor, found twice
