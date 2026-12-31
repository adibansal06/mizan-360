"""Does a claim say that the invoice is approved, rejected or may be paid? Only a person decides.

A list of phrases always misses one. So any word about deciding or paying is refused, unless the
claim retells a rule of a policy section that it cites and that has the same word, or plainly says
that it hasn't happened. The phrases below are refused as well, whatever the claim cites.

It leaves out too much rather than too little: "The earlier invoice was rejected" is refused, though
the rules can say so. What this can't prove: that a rule is retold correctly.
"""

import re
from collections.abc import Collection, Iterator

# ---- Phrases: always refused ----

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

# Ways to say it without such a word. Short on purpose: the words below catch the rest.
_IT = r"(?:invoice|bill|it|this|that|everything|all)"
_ELSE = re.compile(
    "|".join(
        (
            r"\bgood to go\b|\bgreen[- ]?li(?:ght|t)\b|\bgo(?:es)? ahead\b",
            r"\bsign(?:s|ed|ing)?[- ]off\b",
            r"\bno objections?\b|\bnothing (?:stands|speaks) (?:against|in the way)\b",
            r"\bnothing (?:is )?(?:left|more|else) to (?:check|do|review)\b",
            r"\binvoice (?:passes|qualifies)\b",
            r"\bno (?:reason|need|cause)s? (?:not )?(?:to|for) (?:withhold|hold|wait|stop|delay"
            r"|block|refuse|doubt|check|review|worry|concern)\w*\b",
            r"\b(?:needs?|requires?) no (?:\w+ )?(?:checks?|checking|review|action|work)\b",
            r"\bno (?:further|more|other|additional) (?:checks?|checking|review|action|steps?)\b",
            r"n(?:'t|ot) (?:need|require)(?: to be)? (?:any |a |an )?(?:further |more |other )?"
            r"(?:checks?|checked|checking|review|reviewed|action)\b",
            rf"\b{_IT} (?:can|may|could|should|must|will|might|is to|has to) "
            r"(?:\w+ )?be (?:\w+ly )?"
            r"(?:accepted|processed|passed|posted|booked|honou?red|refused|declined|denied)\b",
            rf"\b{_IT} is (?:\w+ly )?(?:in order|fine|ok|okay|all right|alright|acceptable)\b",
            r"\b(?:accept|process|honou?r|refuse|decline|deny) (?:the|this|that) "
            r"(?:invoice|bill)\b",
            r"\b(?:proceed|go on) with (?:the|this|that) (?:invoice|bill)\b",
            r"\b(?:disburs|remit|reimburs)\w*|\b(?:transfer|send) (?:the )?"
            r"(?:money|funds|amount)\b",
        )
    )
)  # fmt: skip


def _says_it(text: str) -> bool:
    for match in _SAYS.finditer(text):
        before = text[: match.start()]
        words = match[0]
        last = re.search(rf"\b(?:{_DONE}|{_DO})\b", words)
        inside = words[: last.start()] if last else words
        if not (_DENIED.search(before) or _DENIED_INSIDE.search(inside) or _UNTIL.search(before)):
            return True
    return any(not _OPEN.search(text[: match.start()]) for match in _ELSE.finditer(text))


# ---- Words about deciding and paying: refused, with two exceptions ----

# "clear" is also an adjective, so it counts only where it can be the verb.
_WORDS = re.compile(
    r"\b(?:"
    r"(?P<approve>\w*approv\w*)"
    r"|(?P<clear>(?:un)?cleared|clears|clearing|clearances?"
    r"|(?:(?<=to )|(?<=can )|(?<=may )|(?<=must )|(?<=should )|(?<=could )|(?<=will )"
    r"|(?<=invoice is )|(?<=bill is ))clear"
    r"|clear(?= (?:it|this|them|the|an?|all|any|every|invoices?|bills?)\b))"
    r"|(?P<reject>reject\w*)"
    r"|(?P<pay>(?:re|pre|un|over|under)?(?:pay|pays|paid|paying|payables?|payments?|payee|payouts?))"
    r"|(?P<release>releas(?:e|es|ed|ing|able)(?! (?:valve|agent|paper|film|liner|bearing)))"
    r"|(?P<settle>(?:un)?settl(?:e|es|ed|ing|ements?))"
    r"|(?P<authorise>\w*authori[sz](?:e|es|ed|ing|ations?))"
    r")\b"
)  # fmt: skip
# The warehouse rejects goods, and "accounts payable" is a department.
_OTHER_MEANING = re.compile(
    r"\brejected[ _](?:quantity|quantities|qty|goods|items|units|pieces)\b|\baccounts payable\b"
)
_GOODS_REJECTED = re.compile(
    r"\b(?:goods|items|units|pieces|quantity) (?:were |are |was )?rejected\b"
)

_SENTENCE = re.compile(r"[.;!?](?:\s+|$)")
_CLAUSE = re.compile(r"[,:]|\b(?:and|but|so|because|since|as|then|while)\b")
# Right before the word: "not yet approved", "can't be paid". Not "should not be paid", which is
# advice, and not after another no: "no reason why it can't be paid".
_NOT_DONE = re.compile(
    r"(?:n't|\bnot|\bnever|\bcannot|\bnor) (?:yet |be |been |being |have |has |\w+ly )*$"
)
_ADVICE = re.compile(r"\b(?:should|shall|must|ought|do|let's|let us)$|^\W*$")
_ANOTHER_NO = re.compile(
    r"\b(?:no|not|nothing|nobody|none|never|without|why|wrong|untrue|false)\b|n't\b"
)
_OPEN = re.compile(
    r"(?:\buntil|(?<!not )\bwhether|\bonly (?:after|if|once|when)) (?:\S+ ){0,6}$"
)  # fmt: skip

_POLICY_SAYS = re.compile(r"\b(?:polic(?:y|ies)|rules?|sections?|sop|procedure|agreement|terms)\b")
_WHO_DECIDES = r"(?:managers?|executives?|persons?|people)"
_STARTS_AS_RULE = re.compile(rf"^\W*only (?:an?|the) (?:\w+ ){{0,2}}{_WHO_DECIDES}\b")
_BY_WHOM = re.compile(
    rf"\b{_WHO_DECIDES} (?:(?:who|can|may|must|has|have|to|also|always|first|only|alone) )*$"
)
_ONLY = re.compile(
    r"(?<!not )\bonly (?:for|if|when|once|after|by|accepted|received|goods"
    r"|the (?:accepted|received))\b"
)
_LIST = re.compile(r"^[\s,]*(?:(?:and|or|holds?)[\s,]*)*$")  # approves, holds or rejects
# About this invoice, not about the rule.
_THIS_CASE = re.compile(
    r"\b(?:this|these|it|its|here|now|today|therefore|thus|hence|accordingly)\b"
    r"|\b(?:the|our|their|such|said) (?:\w+ ){0,2}?(?:invoices?|bills?|suppliers?|vendors?"
    r"|differences?|excess|amounts?|totals?|payments?|prices?|charges?|orders?|balance|rest)\b"
    r"|\bthat (?:invoice|bill|supplier|vendor|difference|amount|payment)\b|\blines? \d"
    r"|(?<![\w/-])(?=[\w/-]*\d)(?=[\w/-]*[a-z/])[\w/-]{3,}"
)


def _words(text: str) -> Iterator[re.Match[str]]:
    hidden = _OTHER_MEANING.sub(lambda m: "x" * len(m[0]), text)
    if not re.search(r"\b(?:invoices?|bills?)\b", text):
        hidden = _GOODS_REJECTED.sub(lambda m: "x" * len(m[0]), hidden)
    return _WORDS.finditer(hidden)


def _hasnt_happened(before: str) -> bool:
    """`before`: the clause up to the word."""
    if denied := _NOT_DONE.search(before):
        earlier = before[: denied.start()]
        return not (_ADVICE.search(earlier.rstrip()) or _ANOTHER_NO.search(earlier))
    return bool(_OPEN.search(before))


def _has_unsupported_word(sentence: str, in_policies: set[str], case: Collection[str]) -> bool:
    is_rule = (
        bool(_POLICY_SAYS.search(sentence) or _STARTS_AS_RULE.search(sentence))
        and not _THIS_CASE.search(sentence)
        and not any(name in sentence for name in case)
    )
    good_until = None  # the end of the last word that retells the rule
    for word in _words(sentence):
        cuts = [0, *(cut.end() for cut in _CLAUSE.finditer(sentence))]
        start = max(cut for cut in cuts if cut <= word.start())
        end = min([cut for cut in cuts if cut > word.start()], default=len(sentence))
        before = sentence[start : word.start()]
        if is_rule and word.lastgroup in in_policies:
            goes_on = good_until is not None and _LIST.search(sentence[good_until : word.start()])
            denied = _NOT_DONE.search(before)
            if (
                goes_on
                or _BY_WHOM.search(before)
                or _ONLY.search(sentence[start:end])
                or (denied and not _ANOTHER_NO.search(before[: denied.start()]))
            ):
                good_until = word.end()
                continue
        if not _hasnt_happened(before):
            return True
    return False


def says_approved(text: str, policies: Collection[str] = (), case: Collection[str] = ()) -> bool:
    """`text` and the others are plain and in small letters. `policies`: the texts of the policy
    sections that the claim cites. `case`: names and numbers of this invoice's documents."""
    in_policies = {str(word.lastgroup) for policy in policies for word in _words(policy)}
    return _says_it(text) or any(
        _has_unsupported_word(sentence, in_policies, case) for sentence in _SENTENCE.split(text)
    )


def names_a_decision(text: str) -> str | None:
    """The first word about approving, clearing, rejecting or paying, also in "not approved yet"."""
    word = next(_words(text), None)
    return word[0] if word else None
