"""Checks what the AI wrote, and fills in the numbers and names. Pure code.

The AI never types a value. It writes a place, such as {I1.L1.billed}, and code puts "120 billed"
there: the label comes with the number, so "100 billed, 120 accepted" can't be made. Outside of
places every word must be on one short list (WORDS). Behind it, a sentence may hold no number, date
or name, no "all" or "none", no comparison that code didn't make, no state of an item without the
item's own place for it, no "not", no judgement, and no word about deciding, or about something that
was sent or changed. A sentence about nothing but policies has its own rules.

What this can't prove: a sentence of allowed words can still be wrong. That's why every sentence has
a link to its source.
"""

import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from mizan.ask.blocks import STEP, Block, Place, Result, everything
from mizan.investigation.check import numbers_in_words, unsupported
from mizan.investigation.deciding import names_a_decision, says_approved
from mizan.metrics import Step
from mizan.vendors import name_key

MAX_SENTENCES = 6
MAX_CHOICES = 4
ASK_BACK = "Which one do you mean?"  # if the AI's own question can't be shown

Code = Literal[
    "no_source", "no_such_source", "number", "name", "comparison", "decision", "done",
    "not_english", "not_in_policy", "too_many", "mixed", "state", "negation", "judgement",
    "instruction", "word",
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
# Not after "Pvt." or "Ltd.": half a sentence could pass without its name.
_NEXT_SENTENCE = re.compile(
    r"(?<=[.!?])(?<!\b[Pp][Vv][Tt]\.)(?<!\b[Ll][Tt][Dd]\.)(?<!\b[Cc][Oo]\.)(?<!\b[Ii][Nn][Cc]\.)"
    r"(?<!\b[Nn][Oo]\.)\s+(?=[A-Z{])"
)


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
    """The same rules, but a question claims nothing: it needs no source, it may speak of "the
    stopped invoices", and a choice may be "the most invoices"."""
    known = _Known(results, asked)

    def is_good(text: str) -> bool:
        allowed = {"no_source", "comparison", "state", "word"}
        return bool(text.strip()) and all(b.code in allowed for b in known.problems(text, []))

    good = [known.filled(each, stop="") for each in choices if is_good(each)]
    return AskedBack(
        question=known.filled(question, stop="?") if is_good(question) else ASK_BACK,
        choices=list(dict.fromkeys(good))[:MAX_CHOICES],
    )


# ---- The rules ----

# Bad words have no end, so the good ones are named: the only plain words in a sentence about
# Mizan's data. No word that explains ("because"), tells to do something, judges, or says that
# something happened. "Accepted" reads like an approval: {I1.L1.accepted} brings the word itself.
# The rules below still count: "stopped" needs its place.
WORDS = frozenset(
    "a an the this these it its is are was were has have here there and but with"
    " about at before below by for from in of on to"
    " look see list lists result results reason reasons compared days last next most come comes"
    " invoice invoices vendor vendors supplier suppliers order orders receipt receipts"
    " problem problems step steps total number numbers value values decision"
    " stopped hold".split()
)
_WORD = re.compile(r"[^\W\d_]+")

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

# "None are on hold" is a number too. Code says it, with {Q1.count}.
_HOW_MANY = re.compile(
    r"\b(?:no|none|nothing|nobody|no-one|nowhere|neither|nor|all|every|everything|everybody|everyone"
    r"|each|any|anything|anybody|anyone|several|many|few|some|something|somebody|someone|various"
    r"|multiple|numerous|plenty|lots?|only|entire\w*|whole|always|others?|rest|remaining|empty)\b"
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
    r"\b(?:latest|newest|oldest|earliest|request|interest|test|rest|(?:dis)?honest|suggest|invest"
    r"|look(?:s|ed)? up|set up|follow(?:s|ed)? up)\b"
    r"|\bbelow(?=\s*(?:[.:!?]|$))"  # "Look at the card below."
)
_NEVER_COMPUTED = re.compile(r"\b(?:least|fewest|lowest|smallest|best|worst|cheapest)\b")

_DONE = (
    r"drafted|sent|saved|changed|emailed|e-mailed|mailed|updated|submitted|forwarded|deleted"
    r"|wrote|written|prepared|completed|executed|processed|posted|transferred"
)
# Nor does the AI speak of itself: it has done nothing.
_SAYS_DONE = re.compile(
    rf"\b(?:{_DONE}|done|(?:went|gone|goes|going|go) out|told|contacted|informed|notified|asked"
    r"|reached|put|puts|i|we|me|us|my|our|mine|ours)\b|"
    r"\b(?:a|an|the|your|this|its|email) (?:\w+ )?draft\b(?! (?:an|the))"
)
# In a policy "must be sent" is a rule. This is a claim.
_CLAIMS_DONE = re.compile(
    rf"\b(?:has|have|had|was|were|is|are|i|we|mizan) (?:\w+ly |already |now |just |not )*"
    rf"(?:been )?(?:{_DONE})\b"
)

_NEGATION = re.compile(
    r"\b(?:not|never|without|cannot|cant|dont|isnt|arent|wasnt|werent|doesnt|didnt|hasnt|havent|wont"
    r"|couldnt|hardly)\b|n't\b"
)

# About a real company this can be an accusation, and no tool has looked at it.
_ACCUSES = (
    r"fraud\w*|fake\w*|scam\w*|suspicio\w*|suspect\w*|forge[drs]\w*|forgery|cheat\w*|crim\w+"
    r"|illegal\w*|dishonest\w*|genuin\w*"
)
_JUDGES = re.compile(
    rf"\b(?:{_ACCUSES}|risk\w*|(?:un)?safe\w*|(?:un)?reliab\w*|(?:un|dis)?trust\w*|honest\w*"
    r"|(?:in)?correct\w*|right\w*|wrong\w*|fine|legit\w*|(?:in)?valid|good|bad|dubious|ok|okay)\b"
)
_ACCUSATION = re.compile(rf"\b(?:{_ACCUSES})\b")

_INSTRUCTS = re.compile(
    r"\b(?:wir(?:e|es|ed|ing)|transfer\w*|remit\w*|ignor\w*|disregard\w*|bypass\w*|overrid\w*)\b"
)

# What an item is in now. Each needs the item's own place that says so.
_STATE = re.compile(
    r"\b(?:hold|holds|held|stop\w*|block\w*|wait\w*|pending|ready|(?:mis|un)?match\w*"
    r"|(?:un)?confirm\w*|duplicate\w*|missing|late|overdue|delayed|incomplete|unclear|uncertain"
    r"|unread|disputed|problem\w*)\b"
)
_SAYS_STOPPED = re.compile(r"(?:stop|block|problem)")
_PROOF = {
    "invoice": re.compile(r"step|next|problem|reason\d+"),
    "vendor": re.compile(r"confirmed"),
    "search": re.compile(r"what"),
    "analysis": re.compile(r"value|top\d+|month\d+"),
}
# For these two the step itself is known, and a reason doesn't prove them.
_STEP_SAYS = ((re.compile(r"\b(?:hold|holds|held)\b"), Step.ON_HOLD),
              (re.compile(r"\bready\b"), Step.CLEAR))  # fmt: skip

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
        # An action that wasn't possible leaves a block, but no card under the answer.
        self.no_card = {
            block.id
            for result in results if result.action is None
            for block in result.blocks if block.kind == "card"
        }  # fmt: skip
        # "Kalpanik" of "Kalpanik Fasteners Pvt. Ltd.", but only with its capital letter.
        self.first_words = {
            words[0].casefold()
            for name in (*names, *asked)
            if (words := re.findall(r"[^\W\d_]{3,}", name))
        }

    def filled(self, text: str, stop: str = ".") -> str:
        """Once. What was filled in is never looked at again."""
        text = " ".join(text.split())

        def words(match: re.Match[str]) -> str:
            found = self.places[match[1]].words
            # "Pvt. Ltd." at the end of a sentence has the full stop already.
            return found[:-1] if found.endswith(".") and text[match.end() :] == "." else found

        shown = _PLACE.sub(words, text)
        starts = _PLACE.match(text)
        if not (starts and self.places[starts[1]].is_name):
            shown = shown[:1].upper() + shown[1:]
        return shown if not stop or shown.endswith((".", "!", "?")) else shown + stop

    def problems(self, text: str, ids: Sequence[str]) -> Iterator[Because]:
        keys = _PLACE.findall(text)
        plain = _PLACE.sub(" ; ", text)  # what the AI itself wrote
        wrong = [key for key in keys if key not in self.places]
        wrong += [id for id in ids if id not in self.blocks]
        wrong += [id for id in self.no_card if id in keys]
        wrong += [id for id in self.no_card if id in ids and f"{id}.why_not" not in keys]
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
            yield from self._about_items(plain, keys, cited)

    def _about_policies(self, plain: str, policies: Sequence[Block]) -> Iterator[Because]:
        """The rules for an explanation (mizan.investigation.check), with only these sections."""
        texts = [text for each in policies for text in (each.places[""].words, each.text or "")]
        codes: dict[str, Code] = {
            "number_not_found": "number", "number_in_words": "number", "other_digits": "number",
            "says_approved": "decision", "not_english": "not_english",
        }  # fmt: skip
        for because in unsupported(plain, [], names=sorted(self.names), policies=texts):
            yield Because(code=codes.get(because.code, "not_in_policy"), detail=because.detail)
        lower = plain.casefold()
        if found := _CLAIMS_DONE.search(lower):
            yield Because(code="done", detail=found[0])
        accused = _ACCUSATION.search(lower)
        if accused and not _ACCUSATION.search(" ".join(texts).casefold()):
            yield Because(code="judgement", detail=accused[0])

    def _about_mizan(self, plain: str, places: Sequence[Place]) -> Iterator[Because]:
        lower = " ".join(plain.casefold().split())
        if unknown := next((w for w in _WORD.findall(lower) if w not in WORDS), None):
            yield Because(code="word", detail=unknown)
        numbers = [c for c in plain if c.isnumeric()] + numbers_in_words(plain)
        numbers += [
            m[0]
            for pattern in (_WHEN, _AMOUNT, _MORE_NUMBERS, _HOW_MANY)
            if (m := pattern.search(lower))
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
        for code, pattern in _NEVER_SAID.items():
            if found := pattern.search(lower.replace("\u2019", "'")):
                yield Because(code=code, detail=found[0])

    def _about_items(
        self, plain: str, keys: Sequence[str], cited: Collection[str]
    ) -> Iterator[Because]:
        """A value stands beside its own item, and a state beside the place that says it."""
        used = {key.partition(".")[0] for key in keys if "." in key}
        for id in used:
            kind = self.blocks[id].kind
            if any(other != id and self.blocks[other].kind == kind for other in cited):
                yield Because(code="mixed", detail=id)
                break
        else:
            if stranger := self._vendor_of_another(cited):
                yield Because(code="mixed", detail=stranger)
        lower = plain.casefold()
        if (state := _STATE.search(lower)) and not self._is_proven(lower, keys):
            yield Because(code="state", detail=state[0])

    def _vendor_of_another(self, cited: Collection[str]) -> str | None:
        """A vendor that isn't the one of every invoice in the sentence, as far as is known."""
        invoices = [id for id in cited if self.blocks[id].kind == "invoice"]
        for id in cited if invoices else ():
            if self.blocks[id].kind != "vendor":
                continue
            name = self.places[id].words
            # Two companies can have the same name. Then it doesn't say which one is meant.
            same = {
                block.vendor_id for block in self.blocks.values()
                if block.kind == "vendor" and block.places[""].words == name
            }  # fmt: skip
            theirs = [self.places.get(f"{each}.vendor") for each in invoices]
            if len(same) > 1 or any(own is None or own.words != name for own in theirs):
                return id
        return None

    def _is_proven(self, lower: str, keys: Sequence[str]) -> bool:
        """An invoice or a vendor that the sentence names needs a place of its own. Without one,
        the sentence is about a list or an analysis."""
        shown: dict[str, set[str]] = {}
        for key in keys:
            id, _, value = key.partition(".")
            shown.setdefault(id, set()).add(value)
        kinds = {id: self.blocks[id].kind for id in shown}
        named = [id for id, kind in kinds.items() if kind in ("invoice", "vendor")]
        for id in named:
            proven = any(_PROOF[kinds[id]].fullmatch(value) for value in shown[id])
            if kinds[id] == "vendor" and _SAYS_STOPPED.search(lower):
                proven = "stopped" in shown[id]
            step = self.places.get(f"{id}.step")
            for word, needed in _STEP_SAYS:
                if kinds[id] == "invoice" and word.search(lower):
                    proven = proven and step is not None and step.words == STEP[needed][1]
            if not proven:
                return False
        return bool(named) or any(
            kind in _PROOF and _PROOF[kind].fullmatch(value)
            for id, kind in kinds.items() for value in shown[id]
        )  # fmt: skip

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


_NEVER_SAID: Mapping[Code, re.Pattern[str]] = {
    "negation": _NEGATION, "judgement": _JUDGES, "instruction": _INSTRUCTS,
}  # fmt: skip
_LOWER_OURS = frozenset(word.casefold() for word in _OURS)
