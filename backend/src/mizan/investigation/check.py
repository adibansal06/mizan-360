"""Checks what the AI wrote against the evidence. Pure code, and each claim on its own.

A claim passes only if every id it cites exists, every number, date and document number in it stands
in the evidence that it cites, and so do quoted words. It may never say that the invoice is approved
or may be paid. Where a rule can't be sure, the claim is left out.

What this can't prove: that a sentence means the same as its source. "100 were rejected" passes if
the source says that 100 were accepted. That's why the evidence is one click away.
"""

import re
import unicodedata
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal

from pydantic import BaseModel, ConfigDict

from mizan.investigation.answer import Action, Answer, Claim
from mizan.investigation.evidence import Pack, PolicyText, RuleReason, Value

Part = Literal["facts", "interpretation", "unknowns", "conflicts"]
Code = Literal[
    "no_source", "no_such_source", "number_not_found", "number_in_words", "quote_not_found",
    "says_approved", "not_english",
]  # fmt: skip


class LeftOutBecause(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: Code
    detail: str | None = None  # the words of the claim that aren't supported


class LeftOut(BaseModel):
    part: Part
    text: str
    ids: list[str]
    because: list[LeftOutBecause]


class Checked(BaseModel):
    facts: list[Claim] = []
    interpretation: list[Claim] = []
    conflicts: list[Claim] = []
    unknowns: list[str] = []
    actions: list[Action] = []
    left_out: list[LeftOut] = []


def check(answer: Answer, pack: Pack) -> Checked:
    sources: dict[str, RuleReason | Value | PolicyText] = {}
    sources |= {reason.id: reason for reason in pack.reasons}
    sources |= {value.id: value for value in pack.values}
    sources |= {policy.id: policy for policy in pack.policies}
    # What strangers wrote freely, the longest first. See _Known.free.
    free = sorted(
        {_plainly(v.text).casefold() for v in pack.values if v.kind == "text" and v.text},
        key=len, reverse=True,
    )  # fmt: skip
    checked = Checked(actions=list(dict.fromkeys(answer.actions)))

    def problems(text: str, ids: Sequence[str], needs_source: bool) -> list[LeftOutBecause]:
        found = []
        if needs_source and not ids:
            found.append(LeftOutBecause(code="no_source"))
        found += [LeftOutBecause(code="no_such_source", detail=i) for i in ids if i not in sources]
        cited = _Known.of([sources[i] for i in ids if i in sources], free)
        return [*found, *_unsupported(text, cited)]

    parts: list[tuple[Part, list[Claim], list[Claim]]] = [
        ("facts", answer.facts, checked.facts),
        ("interpretation", answer.interpretation, checked.interpretation),
        ("conflicts", answer.conflicts, checked.conflicts),
    ]
    for part, claims, good in parts:
        for claim in claims:
            ids = list(dict.fromkeys(claim.ids))
            if because := problems(claim.text, ids, part == "facts"):
                checked.left_out.append(
                    LeftOut(part=part, text=claim.text, ids=ids, because=because)
                )
            else:
                good.append(Claim(text=claim.text, ids=ids))
    # An unknown cites nothing, so all of the evidence counts.
    everything = _Known.of(sources.values(), free, [missing.text for missing in pack.missing])
    for text in answer.unknowns:
        if because := list(_unsupported(text, everything)):
            checked.left_out.append(LeftOut(part="unknowns", text=text, ids=[], because=because))
        else:
            checked.unknowns.append(text)
    return checked


# ---- Reading a text: which numbers, dates and names are in it? ----


@dataclass(frozen=True)
class _Number:
    amount: Decimal
    kind: Literal["money", "percent", "plain"]
    currency: str | None = None


@dataclass
class _Found:
    """Each with the words it was read from."""

    numbers: list[tuple[_Number, str]] = field(default_factory=list)
    dates: list[tuple[date, str]] = field(default_factory=list)
    printed_dates: list[tuple[tuple[int, int, int], str]] = field(default_factory=list)
    labels: list[tuple[tuple[str, int], str]] = field(default_factory=list)  # ("line", 2)
    names: list[str] = field(default_factory=list)  # GRN-778


_MONTHS = {
    name: number
    for number, names in enumerate(
        ("jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july",
         "aug august", "sep sept september", "oct october", "nov november", "dec december"),
        start=1,
    )
    for name in names.split()
}  # fmt: skip
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_START, _END = r"(?<![\w])", r"(?![\w])"
_LABELS = re.compile(
    rf"{_START}(?:(line|row|page|section|version)\s+(\d+)"
    r"|(lines|rows|pages|sections|versions)\s+(\d+(?:\s*(?:,\s*and|,|and|&|to)\s*\d+)*)"
    rf"|(v)(\d+)){_END}(?![,.]\d)",
    re.IGNORECASE,
)
_WORDED = re.compile(
    rf"{_START}(?:(?P<d>\d{{1,2}})(?:st|nd|rd|th)?[\s-]+(?:of\s+)?(?P<m>{_MONTH})\.?,?[\s-]+"
    rf"(?P<y>\d{{4}}|\d{{2}})"
    rf"|(?P<m2>{_MONTH})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>\d{{4}})"
    rf"|(?P<y3>\d{{4}})-(?P<m3>\d{{2}})-(?P<d3>\d{{2}})){_END}",
    re.IGNORECASE,
)
_PRINTED = re.compile(rf"{_START}(\d{{1,2}})([/.-])(\d{{1,2}})\2(\d{{4}}|\d{{2}}){_END}")
# A word with a digit and a letter in it, or digits joined by / or -.
_NAME = re.compile(
    r"(?<![\w/-])(?=[\w./-]*\d)(?:[\w.]*[A-Za-z_][\w.]*|[\w.]+(?=[/-]\w))(?:[/-]+[\w.]+)*"
)
_CURRENCIES = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "$": "USD", "usd": "USD",
               "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}  # fmt: skip
_NUMBER = re.compile(
    r"(?:(?P<sign>[₹$€£]|(?<!\w)(?:rs\.?|inr|usd|eur|gbp))\s*)?"
    r"-?(?P<n>\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:\s*(?P<pct>%|per\s?cent\b|percent\b)|\s*(?P<after>rupees\b|inr\b|usd\b|eur\b))?",
    re.IGNORECASE,
)
_WITH_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)-?([a-z]{2,})", re.IGNORECASE)


def _plainly(text: str) -> str:
    """One form for what looks the same. Characters that nobody can see are taken out."""
    shown = "".join(
        c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf"
    )
    for signs, sign in (("“”„«»", '"'), ("‘’‚", "'"), ("‐‑‒–—−", "-")):  # noqa: RUF001
        for each in signs:
            shown = shown.replace(each, sign)
    return " ".join(shown.split())


def _date(year: str, month: int, day: str) -> date | None:
    try:
        return date(int(year) + (2000 if len(year) == 2 else 0), month, int(day))
    except ValueError:
        return None


def _read(text: str) -> _Found:
    found = _Found()

    def labels(match: re.Match[str]) -> str:
        name = match[1] or match[3] or "version"
        for number in re.findall(r"\d+", match[2] or match[4] or match[6]):
            found.labels.append(((name.lower().removesuffix("s"), int(number)), match[0]))
        return " ; "

    def worded(match: re.Match[str]) -> str:
        parts = match.groupdict()
        month = parts["m"] or parts["m2"]
        day = _date(
            parts["y"] or parts["y2"] or parts["y3"],
            _MONTHS[month.lower()] if month else int(parts["m3"]),
            parts["d"] or parts["d2"] or parts["d3"],
        )
        if day is None:
            return match[0]
        found.dates.append((day, match[0]))
        return " ; "

    def printed(match: re.Match[str]) -> str:
        year = int(match[4]) + (2000 if len(match[4]) == 2 else 0)
        found.printed_dates.append(((int(match[1]), int(match[3]), year), match[0]))
        return " ; "

    def name(match: re.Match[str]) -> str:
        word = match[0].rstrip(".")
        if with_unit := _WITH_UNIT.fullmatch(word):  # 120-unit, 5kg
            return f"{with_unit[1]} {with_unit[2]}"
        found.names.append(word)
        return " ; "

    rest = text
    for pattern, use in ((_LABELS, labels), (_WORDED, worded), (_PRINTED, printed), (_NAME, name)):
        rest = pattern.sub(use, rest)
    for match in _NUMBER.finditer(rest):
        try:
            amount = abs(Decimal(match["n"].replace(",", "")))
        except InvalidOperation:  # digits of another script
            continue
        sign = (match["sign"] or match["after"] or "").lower()
        if match["pct"]:
            number = _Number(amount, "percent")
        elif sign:
            number = _Number(amount, "money", "INR" if sign == "rupees" else _CURRENCIES[sign])
        else:
            number = _Number(amount, "plain")
        found.numbers.append((number, match[0].strip()))
    return found


# ---- What the cited evidence says ----


@dataclass
class _Known:
    """`free`: descriptions and names, as a supplier wrote them. A sentence such as "The PO price is
    999" can stand there, so a number in it proves nothing. The whole text may be named, and so may
    a code in it, such as 6205-2RS."""

    free: Sequence[str] = ()
    texts: list[str] = field(default_factory=list)  # to look for quotes in
    numbers: set[_Number] = field(default_factory=set)
    dates: set[date] = field(default_factory=set)
    printed_dates: set[tuple[int, int, int]] = field(default_factory=set)
    labels: set[tuple[str, int]] = field(default_factory=set)
    names: set[str] = field(default_factory=set)

    @classmethod
    def of(
        cls,
        sources: Iterable[RuleReason | Value | PolicyText],
        free: Sequence[str],
        more: Iterable[str] = (),
    ) -> "_Known":
        known = cls(free)
        for text in more:
            known._text(text)
        for source in sources:
            if isinstance(source, RuleReason):
                known._reason(source)
            elif isinstance(source, Value):
                known._value(source)
            else:
                known._text(source.title)
                known._text(source.text)
                known._text(source.heading)
                known.labels |= {("version", source.version), ("page", source.page)}
                if number := re.match(r"\d+", source.heading):
                    known.labels.add(("section", int(number[0])))
        return known

    def _text(self, text: str) -> None:
        plain = _plainly(text)
        self.texts.append(plain.casefold())
        rest = plain.casefold()
        for words in self.free:
            if words in rest and re.search(r"\d", words):
                self._name(words)
                self.names |= {name.casefold() for name in _read(words).names}
                rest = rest.replace(words, " ; ")
        found = _read(rest)
        self.numbers |= {number for number, _ in found.numbers}
        self.dates |= {day for day, _ in found.dates}
        self.printed_dates |= {day for day, _ in found.printed_dates}
        self.labels |= {label for label, _ in found.labels}
        self.names |= {name.casefold() for name in found.names}

    def _name(self, name: str | None) -> None:
        """A document's number or another printed text. It may hold spaces."""
        if name:
            self.names.add(_plainly(name).casefold())

    def _reason(self, reason: RuleReason) -> None:
        self._text(reason.sentence)
        if reason.line is not None:
            self.labels |= {("line", reason.line), ("row", reason.line)}
        if reason.difference is not None:
            self.numbers.add(_Number(abs(Decimal(reason.difference)), "plain"))
        for name, limit in reason.limits.items():
            if name.endswith("_pct"):
                self.numbers.add(_Number(Decimal(limit), "percent"))
            elif name.endswith("_abs"):
                self.numbers.add(_Number(Decimal(limit), "money", "INR"))
            else:
                self.numbers.add(_Number(Decimal(limit), "plain"))

    def _value(self, value: Value) -> None:
        self._name(value.number)
        if value.page is not None:
            self.labels.add(("page", value.page))
        if value.line is not None:
            self.labels |= {("line", value.line), ("row", value.line)}
        for text in filter(None, (value.text, value.value)):
            plain = _plainly(text)
            self.texts.append(plain.casefold())
            if value.kind in ("money", "price", "quantity", "rate"):
                kinds: dict[str, Literal["money", "percent", "plain"]] = {
                    "quantity": "plain", "rate": "percent",
                }  # fmt: skip
                kind = kinds.get(value.kind, "money")
                for number, _ in _read(plain).numbers:
                    currency = value.currency if kind == "money" else None
                    self.numbers.add(_Number(number.amount, kind, currency))
            else:
                self._text(plain)
                if value.kind != "date" and re.search(r"\d", plain):
                    self._name(plain)

    # ---- Does it say this? ----

    def has_number(self, wanted: _Number) -> bool:
        return any(
            known.amount == wanted.amount
            and (
                wanted.kind == "plain"
                or (
                    known.kind == wanted.kind
                    and (None in (known.currency, wanted.currency)
                         or known.currency == wanted.currency)
                )
            )
            for known in self.numbers
        )  # fmt: skip

    def has_printed_date(self, day: tuple[int, int, int]) -> bool:
        return day in self.printed_dates or any((d.day, d.month, d.year) == day for d in self.dates)

    def without_names(self, text: str) -> str:
        """Takes out the printed names that are cited, the longest first."""
        for name in sorted(self.names, key=len, reverse=True):
            if len(name) >= 4:
                text = re.sub(rf"(?<![\w/-]){re.escape(name)}(?![\w/-])", " ; ", text, flags=re.I)
        return text


# ---- The rules ----


def _unsupported(text: str, known: _Known) -> Iterator[LeftOutBecause]:
    plain = _plainly(text)
    lower = plain.casefold()
    for quote in _quotes(known.without_names(plain)):
        wanted = quote.casefold().strip(" .,;:")
        if wanted and not any(wanted in each for each in known.texts):
            yield LeftOutBecause(code="quote_not_found", detail=quote)
    foreign = [
        word for word in re.findall(r"\w+", lower)
        if any(c.isalpha() and not c.isascii() for c in word)
        and not any(word in each for each in known.texts)
    ]  # fmt: skip
    if foreign:
        yield LeftOutBecause(code="not_english", detail=foreign[0])
    found = _read(known.without_names(plain))
    wrong = [words for number, words in found.numbers if not known.has_number(number)]
    wrong += [words for day, words in found.dates if day not in known.dates]
    wrong += [words for day, words in found.printed_dates if not known.has_printed_date(day)]
    wrong += [words for label, words in found.labels if label not in known.labels]
    wrong += [name for name in found.names if name.casefold() not in known.names]
    for words in dict.fromkeys(wrong):
        yield LeftOutBecause(code="number_not_found", detail=words)
    for word in _number_words(lower, known.texts):
        yield LeftOutBecause(code="number_in_words", detail=word)
    if says_approved(lower):
        yield LeftOutBecause(code="says_approved")


def _quotes(text: str) -> list[str]:
    double = re.findall(r'"([^"]*)"', text)
    if text.count('"') % 2:  # one that never ends: everything after it is quoted
        double.append(text.rpartition('"')[2])
    single = re.findall(r"(?<!\w)'([^']+(?:'\w[^']*)*)'(?!\w)", text)
    return [quote for quote in (*double, *single) if quote.strip()]


_COUNTING = (
    "zero two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen"
    " sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety"
    " hundred hundreds thousand thousands lakh lakhs lac lacs crore crores million millions billion"
    " dozen dozens"
).split()
_MULTIPLES = "half twice double doubled triple tripled quarter third thirds".split()
_IS_NO_NUMBER = re.compile(
    r"\b(?:two|three)[- ]ways?\b"  # the names of the two ways to match
    r"|\b(?:no|any|every|some|each|this|that|the|which|another|only)[- ]?one\b"
    r"|\bone (?:of|another)\b"
)


def _number_words(lower: str, texts: Collection[str]) -> list[str]:
    words = re.findall(r"[a-z]+", _IS_NO_NUMBER.sub(" ", lower))
    counted = [word for word in words if word in _COUNTING or word == "one"]
    multiples = [
        word for word in words
        if word in _MULTIPLES and not any(re.search(rf"\b{word}\b", text) for text in texts)
    ]  # fmt: skip
    return list(dict.fromkeys([*counted, *multiples]))


# ---- "This invoice is approved" ----

_DONE = r"(?:approved|cleared|authori[sz]ed|released|paid|payable|settled|passed for payment)"
_DO = r"(?:approve|clear|authori[sz]e|release|pay|settle)"
_ADVERB = r"(?:\w+ly |now |already |thus |therefore |also |then |so |hereby |pre-?)?"
_WHO = r"(?:you|we|i|they|mizan|northline|ap|finance|accounts payable)"
_SAYS = re.compile(
    "|".join(
        (
            # is approved, has been cleared, may be paid, can now be released
            rf"\b(?:is|are|was|were|be|been|being|stands?|as|considered|deemed|marked)"
            rf" {_ADVERB}{_ADVERB}{_DONE}\b",
            rf"\b(?:has|have|had) {_ADVERB}{_DONE}\b",
            rf"\b(?:status|decision|result|outcome|invoice|verdict)\s?[:=-]\s?{_ADVERB}{_DONE}\b",
            rf"\binvoice {_DONE}\b",
            # approve it, please pay, you can clear it, I recommend payment
            rf"(?:^|[.;:!?] ?)(?:please |kindly |now |so )?{_DO}\b",
            rf"\b(?:please|kindly|just|simply) {_DO}\b",
            rf"\b{_WHO} (?:can|may|should|could|must|will|might) {_ADVERB}{_DO}\b",
            rf"\b(?:recommend|suggest|advise|propose)\w* (?:that |to )?(?:\w+ ){{0,3}}"
            rf"(?:{_DO}|approving|clearing|paying|releasing|approval|payment|clearance|{_DONE})\b",
            rf"\b(?:safe|ready|ok|okay|fine|eligible|due|good|suitable|fit|free|qualifies|qualified"
            rf"|valid|acceptable|in order) (?:to|for) (?:be )?"
            rf"(?:{_DO}|{_DONE}|payment|approval|clearance|clearing)\b",
            # payment can be made
            r"\b(?:payment|approval) (?:can|may|should|could|must|will|is|has been|was)"
            r" (?:be |now )*(?:made|released|given|granted|go ahead|proceed|due|allowed|ok|okay"
            r"|fine|safe|issued)",
            r"\b(?:proceed|go ahead) with (?:the )?(?:payment|approval)\b",
        )
    )
)
# "It has not been approved", "it can't be paid", "until it is approved". Only right before it, or
# "nothing is wrong and the invoice is approved" would pass.
_DENIED = re.compile(
    r"(?:n't|\bnot|\bnever|\bcannot|\bnor) (?:yet |be |been |being |have |has |\w+ly )*$"
)
_DENIED_INSIDE = re.compile(r"\b(?:not|never)\b|n't\b")
_UNTIL = re.compile(r"\b(?:until|unless|whether|only after|only if|only once|only when)\b[^,;:.]*$")


def says_approved(text: str) -> bool:
    """Any claim that the invoice is approved, cleared or may be paid, or that somebody should do
    it. It leaves out too much rather than too little."""
    lower = _plainly(text).casefold()
    for match in _SAYS.finditer(lower):
        before = lower[: match.start()]
        words = match[0]
        last = re.search(rf"\b(?:{_DONE}|{_DO})\b", words)
        inside = words[: last.start()] if last else words
        if not (_DENIED.search(before) or _DENIED_INSIDE.search(inside) or _UNTIL.search(before)):
            return True
    return False
