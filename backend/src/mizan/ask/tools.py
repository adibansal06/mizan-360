"""The seven tools of Ask Mizan. Written by hand, and they can only read.

The AI gives parameters, never a column, a table or a formula. Each tool runs in a session of its
own that Postgres itself keeps from writing (`reading`). What an invoice is, whose turn it is and
what counts come from mizan.listing and mizan.metrics, so every count here is the length of the list
that its link opens.
"""

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from sqlalchemy import Engine, func, or_, select, text
from sqlalchemy.orm import Session

from mizan import listing
from mizan.ask import blocks
from mizan.ask.blocks import (
    LETTER,
    NEXT,
    STEP,
    STOPS,
    Action,
    ActionKind,
    Analysis,
    Bar,
    Block,
    Kind,
    Place,
    Result,
    VendorRow,
    VendorsFound,
    counted,
    in_words,
    list_filters,
    place,
)
from mizan.ask.help import HELP, ROLE_NAMES, TOPIC_OF, Topic, may, who_may
from mizan.ask.numbers import (
    BY,
    TITLE,
    Measure,
    change_of,
    label_of,
    one_group,
    order_note,
    ordered,
    size_of,
    value_of,
)
from mizan.ask.periods import Period, days_before, days_of, period_words, within
from mizan.db import scope_to_org
from mizan.emails import sending
from mizan.emails.facts import AskFirst, advise
from mizan.emails.states import EmailState
from mizan.investigation.evidence import day_of
from mizan.listing import DateOf, Filters, Found, GroupBy, Numbers, Sort
from mizan.logging import mask_text
from mizan.metrics import Acts, Step, StoppedBy
from mizan.models import (
    Discrepancy,
    Document,
    EmailMessage,
    Invoice,
    InvoiceLine,
    LineResultRow,
    ReconciliationRun,
    Vendor,
    VendorAlias,
    VendorContact,
)
from mizan.policy import Permission, Role, is_allowed
from mizan.reconciliation import runs
from mizan.reconciliation.engine import ReconInput, money, plain
from mizan.reconciliation.invoice_numbers import normalised
from mizan.search import Answer
from mizan.vendors import name_key

MAX_ROWS = 10
MAX_GROUPS = 12
MAX_VENDORS = 50  # on the screen. The AI sees MAX_ROWS of them
MAX_SECTIONS = 3
MAX_LINES = 15
MAX_REASONS = 8
FEW = 5  # fewer invoices than this prove little
MAX_NAMES = 4  # as many as there can be choices
SIMILAR_FROM = 0.4  # word_similarity of pg_trgm. It only suggests


class NotPossible(Exception):
    """The tool can't do this with these parameters. The message is ours, and goes to the AI."""


# ---- The parameters. Nothing else gets in ----


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _text(longest: int) -> Any:
    return StringConstraints(
        strip_whitespace=True, min_length=1, max_length=longest, pattern=r"^[^\x00]*$"
    )


Name = Annotated[str, _text(100)]
InvoiceId = Annotated[str, StringConstraints(pattern=r"^I[1-9]\d{0,2}$")]


class NewestOrOldest(StrEnum):
    NEWEST = "newest"
    OLDEST = "oldest"


class _Which(_Params):
    vendor: Name | None = None
    order_number: Name | None = None
    acts: Acts | None = None
    step: Step | None = None
    problems: list[StoppedBy] = Field(default=[], max_length=len(StoppedBy))
    period: Period | None = None
    date_of: DateOf = DateOf.UPLOAD


class FindInvoices(_Which):
    sort: NewestOrOldest = NewestOrOldest.NEWEST


class AnalyseInvoices(_Which):
    measure: Measure
    group_by: GroupBy | None = None
    compare_with_before: bool = False


class ShowInvoice(_Params):
    invoice: Name  # its number, or an id such as I1
    vendor: Name | None = None


class SearchPolicies(_Params):
    question: Annotated[str, _text(300)]
    invoice: InvoiceId | None = None


class ListVendors(_Params):
    name: Name | None = None
    unconfirmed_only: bool = False
    without_address_only: bool = False


class OfferAction(_Params):
    kind: ActionKind
    invoice: InvoiceId


class ShowHelp(_Params):
    topic: Topic


class Tool(StrEnum):
    FIND_INVOICES = "find_invoices"
    ANALYSE_INVOICES = "analyse_invoices"
    SHOW_INVOICE = "show_invoice"
    SEARCH_POLICIES = "search_policies"
    LIST_VENDORS = "list_vendors"
    OFFER_ACTION = "offer_action"
    SHOW_HELP = "show_help"


PARAMS: Mapping[Tool, type[_Params]] = {
    Tool.FIND_INVOICES: FindInvoices,
    Tool.ANALYSE_INVOICES: AnalyseInvoices,
    Tool.SHOW_INVOICE: ShowInvoice,
    Tool.SEARCH_POLICIES: SearchPolicies,
    Tool.LIST_VENDORS: ListVendors,
    Tool.OFFER_ACTION: OfferAction,
    Tool.SHOW_HELP: ShowHelp,
}


# Gemini writes the parameters in the order of our form, which is this one. What is thought of first
# must stand first: with `invoice` before `kind`, as in prompt v1, an AI that starts with `kind`
# can't add the invoice any more.
ORDER = (
    "topic", "kind", "measure", "group_by", "vendor", "order_number", "acts", "step", "problems",
    "period", "date_of", "compare_with_before", "sort", "invoice", "question", "name",
    "unconfirmed_only", "without_address_only",
)  # fmt: skip


def parse_params(tool: Tool, given: Mapping[str, Any]) -> _Params:
    """Raises NotPossible, without repeating what was given."""
    try:
        return PARAMS[tool].model_validate(given)
    except ValidationError as exc:
        own = PARAMS[tool].model_fields
        ours = {name for each in PARAMS.values() for name in each.model_fields}
        found: dict[str, set[str]] = {"Missing": set(), "Leave out": set(), "Not right": set()}
        for error in exc.errors():
            name = str(error["loc"][0]) if error["loc"] else "the combination"
            if name in own:
                found["Missing" if error["type"] == "missing" else "Not right"].add(name)
            else:
                found["Leave out"].add(name if name in ours else "a parameter that doesn't exist")
        said = " ".join(f"{k}: {', '.join(sorted(names))}." for k, names in found.items() if names)
        raise NotPossible(
            f"{tool} can't take these parameters. {said} It takes only these, in this order:"
            f" {', '.join(sorted(own, key=ORDER.index))}."
        ) from None


# ---- Reading. Postgres refuses every write in here ----

_READ_ONLY = text("SET TRANSACTION READ ONLY")
_TIME_LIMIT = text("SET LOCAL statement_timeout = '3s'")


@contextmanager
def reading(engine: Engine, org_id: UUID) -> Iterator[Session]:
    with Session(engine) as db:
        scope_to_org(db, org_id)
        db.execute(_READ_ONLY)
        db.execute(_TIME_LIMIT)
        yield db
        db.expunge_all()  # what was read stays usable after the session
        db.rollback()


class SearchPolicy(Protocol):
    def __call__(self, question: str, *, vendor_id: UUID | None, on: date) -> Answer: ...


# ---- Which vendor is meant? ----


@dataclass(frozen=True)
class _Vendor:
    id: UUID | None = None
    name: str = ""
    printed: str | None = None  # no linked vendor: search the text
    several: Sequence[tuple[UUID | None, str]] = ()
    similar: Sequence[str] = ()


def _in_use() -> Any:
    """Not one that nobody confirmed and no document is linked to (vendors.is_unused)."""
    linked = select(Document.id).where(Document.vendor_id == Vendor.id).exists()
    return or_(Vendor.status == "confirmed", linked)


def _named(db: Session, q: str) -> Any:
    """Part of its name, of another name it goes by, or of a name printed on its documents. Also
    without "Pvt. Ltd." and punctuation."""
    key = name_key(q) or q.casefold()
    alike = [id for id, each in db.execute(select(Vendor.id, Vendor.name)) if _fits(key, each)]
    known_as = select(VendorAlias.vendor_id).where(
        or_(
            VendorAlias.name.icontains(q, autoescape=True),
            VendorAlias.name_key.contains(key, autoescape=True),
        )
    )
    printed = select(Document.vendor_id).where(Document.vendor_name.icontains(q, autoescape=True))
    return or_(Vendor.id.in_(alike), Vendor.id.in_(known_as), Vendor.id.in_(printed))


def _fits(key: str, vendor: str | None) -> bool:
    return vendor is not None and key in name_key(vendor)


def find_vendor(db: Session, q: str) -> _Vendor:
    """vendors.search() finds only confirmed ones. A question can be about any."""
    rows = db.execute(
        select(Vendor.id, Vendor.name).where(_in_use(), _named(db, q))
        .order_by(func.lower(Vendor.name).nulls_last(), Vendor.id)
    ).all()  # fmt: skip
    exact = [row for row in rows if row.name and name_key(row.name) == name_key(q)]
    if len(exact) == 1:
        rows = exact
    if len(rows) == 1:
        return _Vendor(id=rows[0].id, name=rows[0].name or q)
    if rows:
        return _Vendor(several=[(row.id, row.name or "a vendor without a name")
                                      for row in rows])  # fmt: skip
    printed = db.scalars(
        select(Document.vendor_name).distinct()
        .where(Document.vendor_id.is_(None), Document.doc_type == "invoice",
               Document.vendor_name.icontains(q, autoescape=True))
        .order_by(Document.vendor_name)
    ).all()  # fmt: skip
    companies = {name_key(each): each for each in printed if each}
    if len(companies) == 1:
        return _Vendor(printed=q, name=next(iter(companies.values())))
    if companies:
        return _Vendor(several=[(None, each) for each in companies.values()])
    return _Vendor(similar=_similar_names(db, q))


def _similar_names(db: Session, q: str) -> list[str]:
    alike = func.word_similarity(name_key(q), func.lower(Vendor.name))
    also = func.word_similarity(name_key(q), func.lower(Document.vendor_name))
    found = [
        *db.execute(select(Vendor.name, alike).where(_in_use(), alike >= SIMILAR_FROM)),
        *db.execute(
            select(Document.vendor_name, also).distinct()
            .where(Document.vendor_id.is_(None), Document.doc_type == "invoice",
                   also >= SIMILAR_FROM)
        ),
    ]  # fmt: skip
    ranked = sorted(found, key=lambda row: (-row[1], row[0]))
    return list({name_key(row[0]): row[0] for row in ranked}.values())[:MAX_NAMES]


# ---- The tools ----


@dataclass
class Toolbox:
    """For one question. `results` are those of the tools that ran already, in turn."""

    read: Callable[[], AbstractContextManager[Session]]
    search: SearchPolicy
    role: Role
    today: date  # in India, when the question was asked
    results: list[Result] = field(default_factory=list)

    def run(self, tool: Tool, given: Mapping[str, Any]) -> Result:
        """Raises NotPossible."""
        params = parse_params(tool, given)
        match params:
            case FindInvoices():
                result = self._find_invoices(params)
            case AnalyseInvoices():
                result = self._analyse(params)
            case ShowInvoice():
                result = self._show_invoice(params)
            case SearchPolicies():
                result = self._search_policies(params)
            case ListVendors():
                result = self._list_vendors(params)
            case OfferAction():
                result = self._offer_action(params)
            case ShowHelp():
                result = self._show_help(params)
            case _:
                raise AssertionError(tool)
        self.results.append(result)
        return result

    # ---- Short ids ----

    def _all_blocks(self) -> list[Block]:
        return [block for result in self.results for block in result.blocks]

    def _id(self, kind: Kind, document_id: UUID | None = None, taken: int = 0) -> str:
        """An invoice keeps its id for the whole question. `taken`: by this result already."""
        same = [block for block in self._all_blocks() if block.kind == kind]
        if document_id is not None:
            for block in same:
                if block.document_id == document_id:
                    return block.id
        highest = max((blocks.id_number(block.id) for block in same), default=0)
        return f"{LETTER[kind]}{highest + 1 + taken}"

    def _invoice_ids(self, documents: Sequence[UUID]) -> list[str]:
        ids: list[str] = []
        new = 0
        known = {b.document_id for b in self._all_blocks() if b.kind == "invoice"}
        for document in documents:
            ids.append(self._id("invoice", document, new))
            new += document not in known
        return ids

    def _opened(self, id: str) -> Block:
        for block in self._all_blocks():
            if block.id == id and block.is_opened:
                return block
        raise NotPossible(f"{id} isn't an invoice that was opened with show_invoice. Open it first")

    # ---- Filters ----

    def _filters(self, db: Session, which: _Which) -> tuple[Filters, str, Result | None]:
        """And what they are called. A result, if the vendor's name fits none or several."""
        words = []
        filters = Filters(
            doc_type="invoice", acts=which.acts, step=which.step,
            problems=tuple(dict.fromkeys(which.problems)), order_number=which.order_number,
        )  # fmt: skip
        if which.vendor:
            vendor = find_vendor(db, which.vendor)
            if vendor.several or not (vendor.id or vendor.printed):
                return filters, "", self._no_single_vendor(which.vendor, vendor)
            filters = replace(filters, vendor_id=vendor.id, q=vendor.printed or "")
            words.append(f"from {mask_text(vendor.name)}")
        if which.order_number:
            words.append(f"for order {blocks.number(which.order_number).words}")
        if which.step:
            words.append(f"with the next step “{STEP[which.step][0]}”")
        if which.acts:
            words.append(f"waiting for: {blocks.ACTS[which.acts]}")
        if filters.problems:
            named = " or ".join(f"“{STOPS[problem]}”" for problem in filters.problems)
            words.append(f"with the problem {named}")
        if which.period:
            filters = within(filters, days_of(which.period, self.today), which.date_of)
            words.append(period_words(days_of(which.period, self.today), which.date_of))
        return filters, ", ".join(words), None

    def _no_single_vendor(self, asked: str, vendor: _Vendor) -> Result:
        said = f"Looked for a vendor called “{mask_text(asked)}”"
        if not vendor.several:
            known = ", ".join(mask_text(name) for name in vendor.similar)
            return Result(
                said=said, found="No such vendor",
                blocks=[
                    self._nothing(f"no vendor is called “{mask_text(asked)}”"),
                    *self._names([(None, name) for name in vendor.similar]),
                ],
                note="No vendor has this name." + (
                    f" Similar names: {known}." if known else " No name is similar."
                ),
            )  # fmt: skip
        n = len(vendor.several)
        return Result(
            said=said, found=f"{n} vendors fit",
            blocks=self._names(vendor.several[:MAX_NAMES]),
            note=f"{n} vendors fit this name, so no invoices are given. Ask back which one is"
                 " meant, with these names as choices.",
        )  # fmt: skip

    def _nothing(self, words: str, keep: Sequence[str] = ()) -> Block:
        """The AI may not write "no" itself, so what wasn't found has a place too."""
        places = {"": place("this search"), "none": place(words, keep=keep)}
        return Block(id=self._id("search"), kind="search", places=places)

    def _names(self, names: Sequence[tuple[UUID | None, str]]) -> list[Block]:
        return [
            Block(id=self._id("vendor", taken=n), kind="vendor", places={"": blocks.name(each)},
                  vendor_id=vendor_id)
            for n, (vendor_id, each) in enumerate(names)
        ]  # fmt: skip

    # ---- find_invoices ----

    def _find_invoices(self, params: FindInvoices) -> Result:
        with self.read() as db:
            filters, what, stop = self._filters(db, params)
            if stop:
                return stop
            sort = Sort(params.sort)
            rows, _ = listing.page(db, filters, sort=sort, limit=MAX_ROWS)
            numbers = listing.numbers(db, filters)
            count = listing.total(db, filters)
            reasons = _reasons(db, [row.document.id for row in rows])
            unlinked, undated = _unlinked(db, params.vendor, filters), _undated(db, filters)
        places = {"count": place(counted(count)), **_sums(numbers)}
        if what:
            places["what"] = place(what)
        notes = []
        if count > len(rows):
            notes.append(f"Only the {len(rows)} {params.sort} are listed here.")
        if unlinked:
            places["unlinked"] = place(
                f"{counted(unlinked)} with this name printed on, but without a linked vendor"
            )
            notes.append("The unlinked ones aren't in the count.")
        if undated:
            places["undated"] = place(f"{counted(undated)} without a certain printed date")
            notes.append("Those without a certain date aren't in the count.")
        id = self._id("search")
        found = [
            Block(id=id, kind="search", places={"": place("this list"), **places}, notes=notes,
                  opens=list_filters(filters, sort)),
        ]  # fmt: skip
        ids = self._invoice_ids([row.document.id for row in rows])
        for each, row in zip(ids, rows, strict=True):
            found.append(_row_block(each, row, reasons.get(row.document.id, ())))
        return Result(
            said="Looked for invoices" + (f" {what}" if what else ""), found=counted(count),
            blocks=found,
        )  # fmt: skip

    # ---- analyse_invoices ----

    def _analyse(self, params: AnalyseInvoices) -> Result:
        measure, by = params.measure, params.group_by
        days = days_of(params.period, self.today) if params.period else None
        if params.compare_with_before and not params.period:
            raise NotPossible("compare_with_before needs a period.")
        before = None
        with self.read() as db:
            filters, what, stop = self._filters(db, params)
            if stop:
                return stop
            now = listing.numbers(db, filters)
            found = listing.groups(db, filters, by, date_of=params.date_of) if by else []
            if params.period and params.compare_with_before:
                earlier = days_before(params.period, self.today)
                before = listing.numbers(db, within(filters, earlier, params.date_of))
            unlinked, undated = _unlinked(db, params.vendor, filters), _undated(db, filters)
        id = self._id("analysis")
        value = value_of(measure, now)
        places = {"": place("these numbers"), "count": place(counted(now.count)),
                  "value": place(value)}  # fmt: skip
        if what:
            places["what"] = place(what)
        notes, for_screen = [], []
        if 0 < now.count < FEW:
            notes.append("Few invoices, so this proves little.")
            for_screen.append("Few invoices, so this proves little.")
        if measure in (Measure.SUM, Measure.AVERAGE) and now.without_total:
            left = f"{counted(now.without_total)} without a certain total"
            places["unknown"] = place(left)
            for_screen.append(f"Left out: {left}.")
        if undated:
            left = f"{counted(undated)} without a certain printed date"
            places["undated"] = place(left)
            for_screen.append(f"Not counted: {left}.")
        if unlinked:
            left = f"{counted(unlinked)} with this name printed on, but without a linked vendor"
            places["unlinked"] = place(left)
            for_screen.append(f"Not counted: {left}.")
        if by is GroupBy.PROBLEM:
            both = "An invoice can have several problems, so these add up to more."
            notes.append(both)
            for_screen.append(both)
        change = None
        if before is not None and params.period:
            earlier = days_before(params.period, self.today)
            places["before"] = place(f"{value_of(measure, before)} in {earlier.words}")
            change = change_of(measure, now, before, earlier.words)
            places["change"] = place(change, compares=True)
            for_screen.append(f"The days before: {earlier.dates}.")
        bars: list[Bar] = []
        if by:
            in_order = ordered(found, by, measure, now)
            shown = in_order[-MAX_GROUPS:] if by is GroupBy.MONTH else in_order[:MAX_GROUPS]
            if left_out := len(in_order) - len(shown):
                places["left_out"] = place(counted(left_out, "more group", "more groups"))
                for_screen.append(f"Not shown: {counted(left_out, 'more group', 'more groups')}.")
            key = "month" if by is GroupBy.MONTH else "top"
            sizes = [size_of(measure, group.numbers, now) for group in shown]
            longest = max(sizes, default=Decimal(0))
            # "The most" isn't true for one of them alone.
            equal = [
                label_of(by, group)
                for group, size in zip(shown, sizes, strict=True)
                if by is not GroupBy.MONTH and size == longest > 0
            ]
            if len(equal) > 1:
                names = f"{', '.join(equal[:-1])} and {equal[-1]}"
                notes.append(f"Equal at the top: {names}. Name them together, never one alone.")
                for_screen.append(f"Equal at the top: {mask_text(names).removesuffix('.')}.")
            for n, (group, size) in enumerate(zip(shown, sizes, strict=True), start=1):
                label = label_of(by, group)
                few = group.numbers.count < FEW
                words = value_of(measure, group.numbers, short=True)
                places[f"{key}{n}"] = place(
                    f"{label} with {value_of(measure, group.numbers)}"
                    + (" (few invoices)" if few else "")
                    + (
                        f", equal with {counted(len(equal) - 1, 'other', 'others')} at the top"
                        if label in equal and len(equal) > 1
                        else ""
                    ),
                    compares=key == "top",
                )
                bars.append(
                    Bar(label=mask_text(label), words=words, few=few,
                        size=float(size / longest) if longest > 0 else 0,
                        opens=one_group(filters, by, group, params.date_of))
                )  # fmt: skip
            notes.append(
                "The months are in order." if by is GroupBy.MONTH else order_note(measure, now)
            )
        said = f"Counted invoices{f' {what}' if what else ''}"
        if by:
            said += f", by {BY[by]}"
        link = list_filters(filters)
        if days is None:
            for_screen.append("Over all invoices in Mizan, whenever they were uploaded.")
        return Result(
            said=said, found=mask_text(value),
            blocks=[Block(id=id, kind="analysis", places=places, notes=notes, opens=link)],
            analysis=Analysis(
                title=TITLE[measure] + (f", by {BY[by]}" if by else ""), words=mask_text(value),
                change=change, bars=bars, opens=link,
                notes=[*([first_up(mask_text(what)) + "."] if what else []), *for_screen],
            ),
        )  # fmt: skip

    # ---- show_invoice ----

    def _show_invoice(self, params: ShowInvoice) -> Result:
        said = f"Opened invoice {blocks.number(params.invoice).words}"
        wanted: UUID | None = None
        for block in self._all_blocks():
            if block.id == params.invoice and block.kind == "invoice":
                wanted, said = block.document_id, f"Opened invoice {block.places[''].words}"
        with self.read() as db:
            found = [wanted] if wanted else _with_number(db, params.invoice)
            if params.vendor and len(found) > 1:
                vendor = find_vendor(db, params.vendor)
                of_vendor = replace(Filters(), vendor_id=vendor.id, q=vendor.printed or "")
                if vendor.id or vendor.printed:
                    found = [each for each in found if _is_among(db, each, of_vendor)]
            if not found:
                asked = blocks.number(params.invoice).words
                nothing = self._nothing(f"no invoice has the number {asked}", keep=[asked])
                return Result(
                    said=said, found="No such invoice", blocks=[nothing],
                    note="No invoice has this number.",
                )  # fmt: skip
            if len(found) > 1:
                rows = listing.of(db, found[:MAX_ROWS])
                ids = self._invoice_ids([row.document.id for row in rows])
                return Result(
                    said=said, found=f"{len(found)} invoices have this number",
                    blocks=[_row_block(i, row, ()) for i, row in zip(ids, rows, strict=True)],
                    note=f"{len(found)} invoices have this number. Say so, or ask back which"
                         " vendor's is meant.",
                )  # fmt: skip
            [row] = listing.of(db, found)
            block = _invoice_block(db, self._id("invoice", row.document.id), row)
        found_blocks = [block]
        topic = TOPIC_OF.get(row.step) if row.step else None
        if topic:
            found_blocks.append(self._help_block(topic))
        label = STEP[row.step][0] if row.step else ""
        return Result(said=said, found=label, blocks=found_blocks)

    # ---- search_policies ----

    def _search_policies(self, params: SearchPolicies) -> Result:
        vendor_id, on = None, self.today
        said = "Searched the policies"
        if params.invoice:
            block = self._opened(params.invoice)
            assert block.document_id is not None  # noqa: S101 - every invoice has one
            with self.read() as db:
                invoice = _invoice(db, block.document_id)
                run = runs.current(db, invoice.id) if invoice else None
                if run:
                    snapshot = ReconInput.model_validate(run.snapshot)
                    vendor_id = snapshot.vendor_id if snapshot.vendor_confirmed else None
                    on = day_of(run)
            said += f" for invoice {block.places[''].words}"
        answer = self.search(params.question, vendor_id=vendor_id, on=on)
        found = []
        for n, section in enumerate(answer.sections[:MAX_SECTIONS]):
            number = re.match(r"\d+", section.heading)
            where = f"section {number[0]}" if number else section.heading
            whose = " (agreement with this supplier)" if section.vendor_id else ""
            found.append(
                Block(
                    id=self._id("policy", taken=n), kind="policy",
                    places={"": place(f"{section.title} v{section.version}, {where}{whose}")},
                    text=mask_text(f"{section.heading}\n{section.text}"),
                    document_id=section.document_id, heading=section.heading,
                )
            )  # fmt: skip
        n = len(found)
        if not found:
            found.append(self._nothing("no policy section answers this"))
        return Result(
            said=said, found=counted(n, "section", "sections"), blocks=found,
            note=None if n else "No policy section answers this.",
            keyword_only=answer.keyword_only,
        )  # fmt: skip

    # ---- list_vendors ----

    def _list_vendors(self, params: ListVendors) -> Result:
        words = []
        with self.read() as db:
            address = (
                select(VendorContact.id)
                .where(VendorContact.vendor_id == Vendor.id, VendorContact.removed_at.is_(None))
                .exists()
            )
            wanted = select(
                Vendor.id, Vendor.name, Vendor.status, address.label("has_address")
            ).where(_in_use())
            if params.name:
                wanted = wanted.where(_named(db, params.name))
                words.append(f"called “{mask_text(params.name)}”")
            if params.unconfirmed_only:
                wanted = wanted.where(Vendor.status != "confirmed")
                words.append("not confirmed yet")
            if params.without_address_only:
                wanted = wanted.where(~address)
                words.append("without an email address")
            rows = db.execute(
                wanted.order_by(func.lower(Vendor.name).nulls_last(), Vendor.id)
            ).all()
            by_vendor = {
                group.key: group.numbers for group in listing.groups(db, Filters(), GroupBy.VENDOR)
            }
            similar = _similar_names(db, params.name) if params.name and not rows else []
        vendors = []
        for row in rows:
            numbers = by_vendor.get(str(row.id), Numbers())
            vendors.append(
                VendorRow(
                    id=row.id, name=mask_text(row.name) if row.name else None,
                    is_confirmed=row.status == "confirmed", invoices=numbers.count,
                    stopped=numbers.stopped, has_address=row.has_address,
                )
            )  # fmt: skip
        what = ", ".join(words)
        said = "Listed the vendors" + (f" {what}" if what else "")
        if not vendors:
            known = f" Similar names: {', '.join(map(mask_text, similar))}." if similar else ""
            return Result(
                said=said, found="No vendor",
                blocks=[
                    self._nothing("no vendor fits" + (f": {what}" if what else "")),
                    *self._names([(None, name) for name in similar]),
                ],
                note="No vendor fits." + known,
            )  # fmt: skip
        unconfirmed = sum(not vendor.is_confirmed for vendor in vendors)
        without = sum(not vendor.has_address for vendor in vendors)
        places = {
            "": place("this list"),
            "count": place(counted(len(vendors), "vendor", "vendors")),
            "unconfirmed": place(
                f"{counted(unconfirmed, 'vendor', 'vendors')} not confirmed yet"),
            "without_address": place(
                f"{counted(without, 'vendor', 'vendors')} without an email address"),
        }  # fmt: skip
        if what:
            places["what"] = place(what)
        notes = ["The page shows the whole list under the answer."]
        if len(vendors) > MAX_ROWS:
            notes.append(f"Only the first {MAX_ROWS} are here.")
        found = [Block(id=self._id("search"), kind="search", places=places, notes=notes)]
        found += [
            Block(
                id=self._id("vendor", taken=n), kind="vendor", vendor_id=vendor.id,
                places={
                    "": blocks.name(vendor.name or "a vendor without a name"),
                    "confirmed": place(
                        "is confirmed" if vendor.is_confirmed else "isn't confirmed yet"),
                    "invoices": place(counted(vendor.invoices)),
                    "stopped": place(f"{counted(vendor.stopped)} stopped"),
                    "address": place(
                        f"has {'an' if vendor.has_address else 'no'} email address"),
                },
            )
            for n, vendor in enumerate(vendors[:MAX_ROWS])
        ]  # fmt: skip
        return Result(
            said=said, found=counted(len(vendors), "vendor", "vendors"), blocks=found,
            vendors=VendorsFound(total=len(vendors), rows=vendors[:MAX_VENDORS]),
        )  # fmt: skip

    # ---- offer_action ----

    def _offer_action(self, params: OfferAction) -> Result:
        """It writes nothing: it puts a card under the answer, and a person presses its buttons."""
        block = self._opened(params.invoice)
        if any(result.action for result in self.results):
            raise NotPossible("There is a card already. Only one for a question.")
        document_id = block.document_id
        assert document_id is not None  # noqa: S101 - every invoice has one
        number, whom = block.places[""].words, block.places.get("vendor")
        email = params.kind is ActionKind.EMAIL
        what = f"an email about invoice {number}" if email else f"an explanation of {number}"
        if email and whom:
            what = f"an email to {whom.words} about invoice {number}"
        said = f"Looked whether {what} is possible"

        def no(why: str) -> Result:
            places = {"": place(what, keep=[number]), "why_not": place(why)}
            return Result(
                said=said, found="Not possible",
                blocks=[Block(id=self._id("card"), kind="card", places=places,
                              document_id=document_id)],
                note="No card is shown. Say why not.",
            )  # fmt: skip

        needed = Permission.SEND_EMAIL if email else Permission.RUN_INVESTIGATION
        if not is_allowed(self.role, needed):
            return no(f"This can be done by {who_may(needed)}")
        with self.read() as db:
            invoice = _invoice(db, document_id)
            run = runs.current(db, invoice.id) if invoice else None
            if invoice is None or run is None:
                return no("This invoice wasn't compared yet, so there is nothing to write about")
            if email:
                if sending.cannot_write(db, invoice, run):
                    return no("This invoice was decided, and something has changed since. Mizan"
                              " can't write this email")  # fmt: skip
                advice = advise(db, invoice, run)
                if advice.about is None:
                    first = " ".join(_ASK_FIRST[each] for each in advice.ask_first)
                    return no(
                        f"Ask your own team first. {first}" if first
                        else "There is nothing to write to the supplier about"
                    )  # fmt: skip
            elif not runs.reasons_of(db, run.id):
                return no("Everything agrees, so there is nothing to explain")
            action = Action(kind=params.kind, document_id=document_id, run_id=run.id)
        return Result(
            said=said, found="Yes",
            blocks=[
                Block(id=self._id("card"), kind="card", document_id=document_id,
                      places={"": place(what, keep=[number])},
                      notes=["A card is under the answer. Nothing has happened yet: the person"
                             " presses its buttons."])
            ],
            action=action,
        )  # fmt: skip

    # ---- show_help ----

    def _help_block(self, topic: Topic) -> Block:
        found = HELP[topic]
        allowed = "you can do this" if may(self.role, topic) else "you can't do this yourself"
        return Block(
            id=self._id("help"), kind="help", heading=topic.value,
            places={
                "": place(f"the steps for “{found.title}”"),
                "title": place(found.title),
                "who": place(f"{who_may(found.permission)} can do this"),
            },
            notes=[f"The person who asks is {ROLE_NAMES[self.role]}: {allowed}.",
                   *found.steps, "The page shows these steps under the answer."],
        )  # fmt: skip

    def _show_help(self, params: ShowHelp) -> Result:
        title = HELP[params.topic].title
        return Result(
            said=f"Looked up the help “{title}”", found="Found",
            blocks=[self._help_block(params.topic)], topic=params.topic,
        )  # fmt: skip


_ASK_FIRST: Mapping[AskFirst, str] = {  # as in the frontend's words.ts
    AskFirst.CONFIRM_VENDOR: "The Finance Manager: is this vendor real? Nobody has confirmed it"
    " yet.",
    AskFirst.FIND_ORDER: "Procurement: which purchase order is this invoice for?",
    AskFirst.FIND_RECEIPT: "The warehouse: did the goods arrive, and where is the goods receipt?",
    AskFirst.CHECK_VENDOR_OF_ORDER: "Procurement: why does the order name another vendor? Don't"
    " write to either of them yet.",
    AskFirst.CHECK_DOCUMENT: "Yourself: check the uncertain values on the documents, and correct"
    " them.",
    AskFirst.CHECK_LINES: "Procurement: which line of the order does each line of the invoice"
    " belong to?",
}


# ---- Filters and counts ----


def _undated(db: Session, filters: Filters) -> int:
    """How many fit everything but the period, because their printed date isn't certain."""
    if filters.dated_from is None:
        return 0
    whole = replace(filters, dated_from=None, dated_to=None)
    return listing.total(db, whole) - listing.total(db, replace(whole, dated_from=date.min))


def _unlinked(db: Session, asked: str | None, filters: Filters) -> int:
    """Beside the invoices of a linked vendor: those that only print the name."""
    if not asked or not filters.vendor_id:
        return 0
    return listing.total(db, replace(filters, vendor_id=listing.UNKNOWN_VENDOR, q=asked))


def _sums(numbers: Numbers) -> dict[str, Place]:
    places = {}
    for n, total in enumerate(numbers.totals):
        key = "total" if n == 0 else f"total{n + 1}"
        places[key] = place(f"a total of {money(total.amount, total.currency)}")
    if numbers.without_total:
        places["unknown"] = place(f"{counted(numbers.without_total)} without a certain total")
    return places


# ---- Invoices ----


def _invoice(db: Session, document_id: UUID) -> Invoice | None:
    return db.scalar(select(Invoice).where(Invoice.document_id == document_id))


def _with_number(db: Session, number: str) -> list[UUID]:
    """The same number, whatever its case, spaces and punctuation. Two suppliers can share one."""
    wanted = normalised(number)
    if not wanted:
        return []
    bare = func.regexp_replace(func.lower(Document.document_number), r"[^[:alnum:]]", "", "g")
    return list(
        db.scalars(
            select(Document.id).where(Document.doc_type == "invoice", bare == wanted)
            .order_by(Document.created_at, Document.id)
        )
    )  # fmt: skip


def _is_among(db: Session, document_id: UUID, filters: Filters) -> bool:
    if filters.vendor_id:
        vendor = select(Document.vendor_id).where(Document.id == document_id)
        return db.scalar(vendor) == filters.vendor_id
    name = db.scalar(select(Document.vendor_name).where(Document.id == document_id)) or ""
    return filters.q.casefold() in name.casefold()


def _reasons(db: Session, documents: Sequence[UUID]) -> dict[UUID, list[str]]:
    """The first two sentences of each newest result that isn't a match."""
    newest = (
        select(Invoice.document_id, func.max(ReconciliationRun.run_no).label("run_no"))
        .join(ReconciliationRun, ReconciliationRun.invoice_id == Invoice.id)
        .where(Invoice.document_id.in_(documents))
        .group_by(Invoice.document_id)
        .subquery()
    )
    found: dict[UUID, list[str]] = {}
    for document, sentence in db.execute(
        select(newest.c.document_id, Discrepancy.sentence)
        .join(Invoice, Invoice.document_id == newest.c.document_id)
        .join(ReconciliationRun, (ReconciliationRun.invoice_id == Invoice.id)
              & (ReconciliationRun.run_no == newest.c.run_no))
        .join(Discrepancy, Discrepancy.run_id == ReconciliationRun.id)
        .order_by(newest.c.document_id, Discrepancy.position)
    ):  # fmt: skip
        found.setdefault(document, []).append(sentence)
    return {document: sentences[:2] for document, sentences in found.items()}


def _invoice_places(row: Found, sentences: Sequence[str]) -> dict[str, Place]:
    document = row.document
    number = document.document_number
    keep = [each for each in (number, row.order_number) if each]
    places = {"": blocks.number(number) if number else place("an invoice without a number")}
    if row.vendor:
        places["vendor"] = blocks.name(row.vendor)
    if row.total is not None:
        places["total"] = place(f"a total of {money(row.total, row.currency)}")
    if row.order_number:
        places["order"] = place(f"order {row.order_number}", keep=keep)
    uploaded = document.created_at.astimezone(listing.INDIA).date()
    places["uploaded"] = place(f"uploaded on {in_words(uploaded)}")
    if row.step:
        places["step"] = place(STEP[row.step][1])
    if row.problem:
        places["problem"] = place(f"the problem “{STOPS[row.problem]}”")
    for n, sentence in enumerate(sentences, start=1):
        places[f"reason{n}"] = place(sentence, compares=True, keep=keep)
    return places


def _row_block(id: str, row: Found, sentences: Sequence[str]) -> Block:
    return Block(id=id, kind="invoice", places=_invoice_places(row, sentences),
                 document_id=row.document.id)  # fmt: skip


def _invoice_block(db: Session, id: str, row: Found) -> Block:
    invoice = _invoice(db, row.document.id)
    run = runs.current(db, invoice.id) if invoice else None
    reasons = runs.reasons_of(db, run.id) if run else []
    places = _invoice_places(row, [each.sentence for each in reasons[:MAX_REASONS]])
    notes = []
    if len(reasons) > MAX_REASONS:
        notes.append(f"{len(reasons) - MAX_REASONS} more reasons stand on the invoice's page.")
    if row.step:
        places["next"] = place(NEXT[row.step])
    if invoice is None or run is None:
        notes.append("Mizan hasn't compared this invoice yet.")
        return Block(id=id, kind="invoice", places=places, notes=notes,
                     document_id=row.document.id, is_opened=True)  # fmt: skip
    snapshot = ReconInput.model_validate(run.snapshot)
    if invoice.document_date and "document_date" not in snapshot.unsure:
        places["dated"] = place(f"dated {in_words(invoice.document_date)}")
    numbers = [receipt.number or "without a number" for receipt in snapshot.receipts]
    named = f"goods receipt{'s' if len(numbers) > 1 else ''} {' and '.join(numbers)}"
    places["receipts"] = place(named if numbers else "no goods receipt", keep=numbers)
    places["checked"] = place(f"compared on {in_words(day_of(run))}")
    places["email"] = place(_email_words(db, invoice))
    descriptions = _descriptions(db, run.id)
    lines = runs.lines_of(db, run.id)
    for line in lines[:MAX_LINES]:
        key = f"L{line.line}"
        if item := descriptions.get(line.line):
            places[f"{key}.item"] = blocks.name(item)
        for name, value, words in (
            ("billed", line.invoiced, "billed"),
            ("accepted", line.accepted, "accepted"),
            ("ordered", line.ordered, "ordered"),
            ("billed_before", line.invoiced_before, "billed on earlier invoices"),
        ):
            if value is not None:
                places[f"{key}.{name}"] = place(f"{plain(value)} {words}")
        for name, value, words in (
            ("price", line.invoice_price, "on the invoice"),
            ("order_price", line.order_price, "on the order"),
        ):
            if value is not None:
                amount = money(value, invoice.currency)
                places[f"{key}.{name}"] = place(f"a price of {amount} {words}")
    if len(lines) > MAX_LINES:
        notes.append(f"{len(lines) - MAX_LINES} more lines stand on the invoice's page.")
    notes.append("Who decided what stands in the list under the answer.")
    return Block(id=id, kind="invoice", places=places, notes=notes, document_id=row.document.id,
                 is_opened=True)  # fmt: skip


def _descriptions(db: Session, run_id: UUID) -> dict[int, str]:
    rows = db.execute(
        select(LineResultRow.line, InvoiceLine.description)
        .join(InvoiceLine, InvoiceLine.id == LineResultRow.invoice_line_id)
        .where(LineResultRow.run_id == run_id, InvoiceLine.description.is_not(None))
    )
    return {line: str(description)[:120] for line, description in rows}


def _email_words(db: Session, invoice: Invoice) -> str:
    states = {
        state: at
        for state, at in db.execute(
            select(EmailMessage.state, func.max(EmailMessage.sent_at))
            .where(EmailMessage.invoice_id == invoice.id).group_by(EmailMessage.state)
        )
    }  # fmt: skip
    if sent := states.get(EmailState.SENT):
        day = in_words(sent.astimezone(listing.INDIA).date())
        return f"the last email to the supplier about it went out on {day}"
    if {EmailState.UNKNOWN, EmailState.SENDING} & {*states}:
        return "an email to the supplier about it that may or may not have gone out"
    return "no email to the supplier about it yet"


def first_up(words: str) -> str:
    return words[:1].upper() + words[1:]
