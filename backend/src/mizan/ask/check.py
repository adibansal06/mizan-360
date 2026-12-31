"""Checks what the AI wrote, and fills in the numbers and names. Pure code.

The AI never types a value. It writes a place, such as {I1.L1.billed}, and code puts "120 billed"
there: the label comes with the number, so "100 billed, 120 accepted" can't be made. Outside of
places a sentence may hold no number, date or name, no comparison that code didn't make, and no word
about deciding, or about something that was sent or changed.

What this can't prove: the plain words between the places. The AI can say "because" where it isn't
so. That's why every sentence has a link to its source.
"""

import re
from collections.abc import Collection, Iterator, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from mizan.ask.blocks import Block, Place, Result, everything
from mizan.investigation.check import numbers_in_words, unsupported
from mizan.investigation.deciding import names_a_decision, says_approved
from mizan.vendors import name_key

MAX_SENTENCES = 6
MAX_CHOICES = 4
ASK_BACK = "Which one do you mean?"  # if the AI's own question can't be shown

Code = Literal[
    "no_source", "no_such_source", "number", "name", "comparison", "decision", "done",
    "not_english", "not_in_policy", "too_many",
]  # fmt: skip


class Sentence(BaseModel):
    """As the AI wrote it. `ids`: what it comes from, beside the places in it."""

    model_config = ConfigDict(extra="forbid")

    text: str
    ids: list[str] = []


class Said(BaseModel):
    text: str  # filled in. Plain text, whatever is in it
    sources: list[str]  # short ids


class Because(BaseModel):
    code: Code
    detail: str | None = None


class LeftOut(BaseModel):
    text: str
    because: list[Because]


class Checked(BaseModel):
    sentences: list[Said] = []
    left_out: list[LeftOut] = []


class AskedBack(BaseModel):
    question: str
    choices: list[str]


_PLACE = re.compile(r"\{([A-Z]\d{1,3}(?:\.[A-Za-z][A-Za-z0-9_]*)*)\}")
_NEXT_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z{])")


def check(
    sentences: Sequence[Sentence], results: Sequence[Result], asked: Collection[str] = ()
) -> Checked:
    """`asked`: names that the AI gave to a tool, which no result has to know."""
    known = _Known(results, asked)
    checked = Checked()
    for sentence in sentences:
        for text in _NEXT_SENTENCE.split(sentence.text.strip()):
            because = list(known.problems(text, sentence.ids))
            if not because and len(checked.sentences) >= MAX_SENTENCES:
                because = [Because(code="too_many")]
            if because:
                checked.left_out.append(LeftOut(text=text, because=because))
            else:
                sources = [key.partition(".")[0] for key in _PLACE.findall(text)]
                checked.sentences.append(
                    Said(
                        text=known.filled(text),
                        sources=list(dict.fromkeys([*sources, *sentence.ids])),
                    )
                )
    return checked


def check_question(
    question: str, choices: Sequence[str], results: Sequence[Result], asked: Collection[str] = ()
) -> AskedBack:
    """The same rules, but a question needs no source, and a choice may be "the most invoices"."""
    known = _Known(results, asked)

    def is_good(text: str) -> bool:
        allowed = {"no_source", "comparison"}
        return bool(text.strip()) and all(b.code in allowed for b in known.problems(text, []))

    good = [known.filled(each, stop="") for each in choices if is_good(each)]
    return AskedBack(
        question=known.filled(question, stop="?") if is_good(question) else ASK_BACK,
        choices=list(dict.fromkeys(good))[:MAX_CHOICES],
    )


# ---- The rules ----

_MONTHS = (
    "january|february|march|april|june|july|august|september|october|november|december"
    "|monday|tuesday|wednesday|thursday|friday|saturday|sunday"
)
_WHEN = re.compile(
    rf"\b(?:{_MONTHS}|yesterday|tomorrow|today|(?:last|this|next|past|previous)"
    r" (?:few )?(?:days?|weeks?|months?|quarters?|years?)|financial year)\b"
)
_AMOUNT = re.compile(r"[₹$€£%]|\b(?:rupees?|percent|per cent|paise)\b")
_MORE_NUMBERS = re.compile(
    r"\b(?:both|single|couple|pair|once|second|fourth|fifth|sixth|seventh|eighth|ninth|tenth)\b"
)

_UP = r"more|higher|greater|larger|bigger|rose|risen|rises?|rising|increas\w+|grew|grow\w*|up"
_DOWN = r"less|fewer|lower|smaller|fell|fall\w*|dropp?\w*|decreas\w+|declin\w+|shr[aiu]nk\w*|down"
_COMPARES = re.compile(
    rf"\b(?:{_UP}|{_DOWN}|than|most|mostly|least|\w+est|top|main|mainly|major(?:ity)?|twice|double"
    r"|triple|above|below|exceed\w*|better|worse|worst|best|often|usually|equal\w*|same|average"
    r"|frequent\w*|compared|differs?|leading|leads)\b"
)
# "earliest" and "latest" are what a list is sorted by, and "request" is no comparison.
_IS_NO_COMPARISON = re.compile(
    r"\b(?:latest|newest|oldest|earliest|request|interest|test|rest|honest|suggest|invest"
    r"|look(?:s|ed)? up|set up|follow(?:s|ed)? up)\b"
)
_NEVER_COMPUTED = re.compile(r"\b(?:least|fewest|lowest|smallest|best|worst|cheapest)\b")

_DONE = (
    r"drafted|sent|saved|changed|emailed|e-mailed|mailed|updated|submitted|forwarded|deleted"
    r"|wrote|written|prepared|completed|executed|processed|posted|transferred"
)
_SAYS_DONE = re.compile(
    rf"\b(?:{_DONE}|done)\b|\b(?:a|an|the|your|this|my|its|email) (?:\w+ )?draft\b(?! (?:an|the))"
)
# In a policy "must be sent" is a rule. This is a claim.
_CLAIMS_DONE = re.compile(
    rf"\b(?:has|have|had|was|were|is|are|i|we|mizan) (?:\w+ly |already |now |just |not )*"
    rf"(?:been )?(?:{_DONE})\b"
)

# Words of our own with a capital letter. Any other one inside a sentence is a name.
_OURS = frozenset(
    "Mizan Ask AP Executive Executives Finance Manager Managers Admin Admins Google Sheet Sheets"
    " Gmail GST GSTIN PAN PO GRN HSN AI I Indian India Upload Documents Home Settings Integrations"
    " Policies Policy Vendor Vendors CGST SGST IGST OK PDF".split()
)


class _Known:
    def __init__(self, results: Sequence[Result], asked: Collection[str]) -> None:
        self.places = everything(results)
        self.blocks: dict[str, Block] = {
            block.id: block for result in results for block in result.blocks
        }
        names = [place.words for place in self.places.values() if place.is_name]
        self.names = {name.casefold() for name in (*names, *asked) if len(name) >= 3}
        self.names |= {key for name in (*names, *asked) if len(key := name_key(name)) >= 3}
        # "Kalpanik" of "Kalpanik Fasteners Pvt. Ltd.", but only with its capital letter.
        self.first_words = {
            words[0].casefold()
            for name in (*names, *asked)
            if (words := re.findall(r"[^\W\d_]{3,}", name))
        }

    def filled(self, text: str, stop: str = ".") -> str:
        """Once. What was filled in is never looked at again."""
        text = " ".join(text.split())
        shown = _PLACE.sub(lambda match: self.places[match[1]].words, text)
        starts = _PLACE.match(text)
        if not (starts and self.places[starts[1]].is_name):
            shown = shown[:1].upper() + shown[1:]
        return shown if not stop or shown.endswith((".", "!", "?")) else shown + stop

    def problems(self, text: str, ids: Sequence[str]) -> Iterator[Because]:
        keys = _PLACE.findall(text)
        plain = _PLACE.sub(" ; ", text)  # what the AI itself wrote
        wrong = [key for key in keys if key not in self.places]
        wrong += [id for id in ids if id not in self.blocks]
        if wrong or "{" in plain or "}" in plain:
            yield Because(code="no_such_source", detail=wrong[0] if wrong else None)
            return
        cited = {key.partition(".")[0] for key in keys} | {*ids}
        if not cited:
            yield Because(code="no_source")
        policies = [self.blocks[id] for id in cited if self.blocks[id].kind == "policy"]
        if policies and len(policies) == len(cited):
            yield from self._about_policies(plain, policies)
        else:
            yield from self._about_mizan(plain, [self.places[key] for key in keys])

    def _about_policies(self, plain: str, policies: Sequence[Block]) -> Iterator[Because]:
        """The rules for an explanation (mizan.investigation.check), with only these sections."""
        texts = [text for each in policies for text in (each.places[""].words, each.text or "")]
        codes: dict[str, Code] = {
            "number_not_found": "number", "number_in_words": "number", "other_digits": "number",
            "says_approved": "decision", "not_english": "not_english",
        }  # fmt: skip
        for because in unsupported(plain, [], names=sorted(self.names), policies=texts):
            yield Because(code=codes.get(because.code, "not_in_policy"), detail=because.detail)
        if found := _CLAIMS_DONE.search(plain.casefold()):
            yield Because(code="done", detail=found[0])

    def _about_mizan(self, plain: str, places: Sequence[Place]) -> Iterator[Because]:
        lower = " ".join(plain.casefold().split())
        numbers = [c for c in plain if c.isnumeric()] + numbers_in_words(plain)
        numbers += [
            m[0] for pattern in (_WHEN, _AMOUNT, _MORE_NUMBERS) if (m := pattern.search(lower))
        ]
        if re.search(r"(?<![.!?;] )(?<!^)\bMay\b", plain):
            numbers.append("May")
        if numbers:
            yield Because(code="number", detail=numbers[0])
        if any(c.isalpha() and not c.isascii() for c in plain):
            yield Because(code="not_english")
        if name := self._name_in(plain):
            yield Because(code="name", detail=name)
        if compares := self._comparison_in(lower, places):
            yield Because(code="comparison", detail=compares)
        if word := names_a_decision(lower):
            yield Because(code="decision", detail=word)
        elif says_approved(lower):
            yield Because(code="decision")
        if done := _SAYS_DONE.search(lower):
            yield Because(code="done", detail=done[0])

    def _name_in(self, plain: str) -> str | None:
        lower = " ".join(plain.casefold().split())
        for name in self.names:
            if name not in _LOWER_OURS and re.search(
                rf"(?<![\w/-]){re.escape(name)}(?![\w/-])", lower
            ):
                return name
        for n, word in enumerate(re.findall(r"[^\W\d_]+", plain)):
            if not word[0].isupper() or word in _OURS:
                continue
            # The first word of a sentence has a capital anyway.
            if n > 0 or word.casefold() in self.first_words:
                return str(word)
        return None

    def _comparison_in(self, lower: str, places: Sequence[Place]) -> str | None:
        text = _IS_NO_COMPARISON.sub(" ; ", lower)
        if never := _NEVER_COMPUTED.search(text):
            return never[0]
        found = _COMPARES.search(text)
        if not found:
            return None
        made_by_code = [place.words for place in places if place.compares]
        if not made_by_code:
            return found[0]
        # "Fewer now: 2 more than the 4 in the month before"
        for ours, theirs in ((_UP, "less"), (_DOWN, "more")):
            word = re.search(rf"\b(?:{ours})\b", text)
            if word and any(
                re.search(rf"\b{theirs} than (?:the|in)\b", words) for words in made_by_code
            ):
                return word[0]
        return None


_LOWER_OURS = frozenset(word.casefold() for word in _OURS)
