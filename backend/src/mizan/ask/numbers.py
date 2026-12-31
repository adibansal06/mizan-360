"""The words for numbers over many invoices, and the order of their groups. The numbers themselves
are worked out by mizan.listing. Currencies are never added, a percentage stands beside the number
that it is of, and a share of nothing is "not known", never 0."""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from uuid import UUID

from mizan import listing
from mizan.ask.blocks import STEP, STOPS, ListFilters, counted, list_filters
from mizan.ask.periods import Days, within
from mizan.listing import DateOf, Filters, Group, GroupBy, Numbers
from mizan.metrics import Step, StoppedBy
from mizan.reconciliation.engine import money, plain


class Measure(StrEnum):
    COUNT = "count"
    SUM = "sum"
    AVERAGE = "average"
    SHARE_STOPPED = "share_stopped"
    MEDIAN_DAYS = "median_days"


BY: Mapping[GroupBy, str] = {
    GroupBy.VENDOR: "supplier", GroupBy.STEP: "next step", GroupBy.PROBLEM: "problem",
    GroupBy.MONTH: "month",
}  # fmt: skip
TITLE: Mapping[Measure, str] = {
    Measure.COUNT: "Number of invoices",
    Measure.SUM: "Sum of the totals",
    Measure.AVERAGE: "Average total",
    Measure.SHARE_STOPPED: "Stopped invoices",
    Measure.MEDIAN_DAYS: "Days from the upload to the final decision",
}


def _percent(part: Decimal | int, whole: Decimal | int) -> str:
    """Never of nothing."""
    return f"{(Decimal(part) * 100 / Decimal(whole)).quantize(Decimal(1), ROUND_HALF_UP)}%"


def _days(value: Decimal) -> str:
    return f"{plain(value.normalize())} {'day' if value == 1 else 'days'}"


def value_of(measure: Measure, numbers: Numbers, *, short: bool = False) -> str:
    """`short`: beside a bar, whose title says what is counted."""
    match measure:
        case Measure.COUNT:
            return str(numbers.count) if short else counted(numbers.count)
        case Measure.SHARE_STOPPED:
            if not numbers.count:
                return "a share that is not known, because there are no invoices"
            if short:
                return f"{numbers.stopped} stopped of {numbers.count}"
            share = _percent(numbers.stopped, numbers.count)
            return f"{numbers.stopped} of {counted(numbers.count)} stopped ({share})"
        case Measure.MEDIAN_DAYS:
            if numbers.median_days is None:
                return "not known" if short else "a median that is not known"
            over = counted(numbers.decided, "decided invoice", "decided invoices")
            days = _days(numbers.median_days)
            return f"{days}, {over}" if short else f"a median of {days} over {over}"
        case _:
            kind = "an average total" if measure is Measure.AVERAGE else "a total"
            if not numbers.totals:
                return "not known" if short else f"{kind} that is not known"
            each = [
                (total.average if measure is Measure.AVERAGE else total.amount, total)
                for total in numbers.totals
            ]
            return " and ".join(
                f"{money(amount, total.currency)}, {counted(total.count)}" if short
                else f"{kind} of {money(amount, total.currency)} over {counted(total.count)}"
                for amount, total in each
            )  # fmt: skip


def change_of(measure: Measure, now: Numbers, before: Numbers, called: str) -> str:
    """The difference, and the percentage with the number that it is of."""

    def compared(ours: Decimal | None, theirs: Decimal | None, show: Callable[[Decimal], str],
                 *, points: bool = False) -> str:  # fmt: skip
        if ours is None or theirs is None:
            return f"a difference from {called} that is not known"
        difference = ours - theirs
        if difference == 0:
            return f"the same as in {called}: {show(ours)}"
        word = "more" if difference > 0 else "less"
        if points:
            return f"{abs(difference)} percentage points {word} than in {called}"
        if theirs == 0:
            return f"{show(abs(difference))} {word} than in {called}, when it was {show(theirs)}"
        percent = _percent(abs(difference), theirs)
        return f"{show(abs(difference))} {word} than the {show(theirs)} in {called} ({percent})"

    if measure is Measure.COUNT:
        return compared(Decimal(now.count), Decimal(before.count), lambda n: str(n))
    if measure is Measure.MEDIAN_DAYS:
        return compared(now.median_days, before.median_days, _days)
    if measure is Measure.SHARE_STOPPED:
        shares = [
            Decimal(_percent(n.stopped, n.count)[:-1]) if n.count else None for n in (now, before)
        ]
        return compared(shares[0], shares[1], str, points=True)
    ours, theirs = (
        {t.currency: t.average if measure is Measure.AVERAGE else t.amount for t in n.totals}
        for n in (now, before)
    )
    nothing = Decimal(0) if measure is Measure.SUM else None
    each = [
        compared(ours.get(currency, nothing), theirs.get(currency, nothing),
                 lambda amount, currency=currency: money(amount, currency))  # type: ignore[misc]
        for currency in dict.fromkeys([*ours, *theirs])
    ]  # fmt: skip
    return " and ".join(each) or f"a difference from {called} that is not known"


def size_of(measure: Measure, numbers: Numbers, whole: Numbers) -> Decimal:
    """What the groups are put in order by, and how long the bar is."""
    match measure:
        case Measure.COUNT:
            return Decimal(numbers.count)
        case Measure.SHARE_STOPPED:
            return Decimal(numbers.stopped)
        case Measure.MEDIAN_DAYS:
            return numbers.median_days or Decimal(0)
    main = whole.totals[0].currency if whole.totals else None
    amounts = [total for total in numbers.totals if total.currency == main]
    if not amounts:
        return Decimal(0)
    return amounts[0].average if measure is Measure.AVERAGE else amounts[0].amount


def ordered(found: Sequence[Group], by: GroupBy, measure: Measure, whole: Numbers) -> list[Group]:
    if by is GroupBy.MONTH:  # those without a date are counted apart
        return sorted((g for g in found if g.key), key=lambda group: str(group.key))
    return sorted(
        found, key=lambda g: (-size_of(measure, g.numbers, whole), g.numbers.count, label_of(by, g))
    )


def order_note(measure: Measure, whole: Numbers) -> str:
    if measure is Measure.SHARE_STOPPED:
        return "The most stopped invoices first, not the highest share."
    if measure in (Measure.SUM, Measure.AVERAGE) and len(whole.totals) > 1:
        return f"The largest amount in {whole.totals[0].currency} first. Currencies aren't added."
    return "The largest first."


def label_of(by: GroupBy, group: Group) -> str:
    match by:
        case GroupBy.VENDOR:
            unnamed = "Vendor not known" if group.key == "none" else "A vendor without a name"
            return group.name or unnamed
        case GroupBy.STEP:
            return STEP[Step(group.key or "")][0]
        case GroupBy.PROBLEM:
            return STOPS[StoppedBy(group.key or "")]
        case GroupBy.MONTH:
            return f"{date.fromisoformat(f'{group.key}-01'):%B %Y}"


def one_group(filters: Filters, by: GroupBy, group: Group, date_of: DateOf) -> ListFilters | None:
    """Exactly the invoices of one bar. Null if the list can't show them."""
    key = group.key or ""
    match by:
        case GroupBy.VENDOR:
            vendor = listing.UNKNOWN_VENDOR if key == "none" else UUID(key)
            return list_filters(replace(filters, vendor_id=vendor))
        case GroupBy.STEP:
            return list_filters(replace(filters, step=Step(key)))
        case GroupBy.PROBLEM:
            # The list shows invoices with any of the problems, so beside others it would be longer.
            alone = not filters.problems or [*filters.problems] == [key]
            return list_filters(replace(filters, problems=(StoppedBy(key),))) if alone else None
        case GroupBy.MONTH:
            first = date.fromisoformat(f"{key}-01")
            last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
            start = filters.dated_from or filters.uploaded_from or first
            end = filters.dated_to or filters.uploaded_to or last
            days = Days(max(first, start), min(last, end), "", "")
            return list_filters(within(filters, days, date_of))
