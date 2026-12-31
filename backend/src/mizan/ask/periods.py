"""The periods that a question can be about, in Indian time. The AI never works out a date."""

from dataclasses import dataclass, replace
from datetime import date, timedelta
from enum import StrEnum

from mizan.ask.blocks import in_words
from mizan.listing import DateOf, Filters


class Period(StrEnum):
    TODAY = "today"
    LAST_7_DAYS = "last_7_days"
    THIS_MONTH = "this_month"
    LAST_MONTH = "last_month"
    LAST_3_MONTHS = "last_3_months"
    THIS_FINANCIAL_YEAR = "this_financial_year"


def _months_before(day: date, months: int) -> date:
    """The same day, or the last one of a shorter month."""
    first = day.replace(day=1)
    for _ in range(months):
        first = (first - timedelta(days=1)).replace(day=1)
    longest = ((first + timedelta(days=31)).replace(day=1) - timedelta(days=1)).day
    return first.replace(day=min(day.day, longest))


@dataclass(frozen=True)
class Days:
    first: date
    last: date
    words: str  # after "in" or before the dates
    before: str  # what the days before them are called

    @property
    def dates(self) -> str:
        if self.first == self.last:
            return in_words(self.first)
        return f"{in_words(self.first)} to {in_words(self.last)}"


def days_of(period: Period, today: date) -> Days:
    first = today.replace(day=1)
    match period:
        case Period.TODAY:
            return Days(today, today, "today", "the day before")
        case Period.LAST_7_DAYS:
            return Days(today - timedelta(days=6), today, "the last 7 days", "the 7 days before")
        case Period.THIS_MONTH:
            return Days(first, today, "this month", "the same days of the month before")
        case Period.LAST_MONTH:
            last = first - timedelta(days=1)
            return Days(last.replace(day=1), last, "last month", "the month before")
        case Period.LAST_3_MONTHS:
            start = _months_before(today, 3) + timedelta(days=1)
            return Days(start, today, "the last 3 months", "the 3 months before")
        case Period.THIS_FINANCIAL_YEAR:
            year = today.year if today.month >= 4 else today.year - 1
            return Days(
                date(year, 4, 1), today, "this financial year", "the same days of the year before"
            )


def days_before(period: Period, today: date) -> Days:
    now = days_of(period, today)
    first, last = now.first, now.last
    match period:
        case Period.TODAY | Period.LAST_7_DAYS:
            length = last - first + timedelta(days=1)
            first, last = first - length, last - length
        case Period.THIS_MONTH:
            first, last = _months_before(first, 1), _months_before(last, 1)
        case Period.LAST_MONTH:
            last = first - timedelta(days=1)
            first = last.replace(day=1)
        case Period.LAST_3_MONTHS:
            last = first - timedelta(days=1)
            first = _months_before(today, 6) + timedelta(days=1)
        case Period.THIS_FINANCIAL_YEAR:
            first, last = _months_before(first, 12), _months_before(last, 12)
    return Days(first, last, now.before, "")


def within(filters: Filters, days: Days, date_of: DateOf) -> Filters:
    if date_of is DateOf.PRINTED:
        return replace(filters, dated_from=days.first, dated_to=days.last)
    return replace(filters, uploaded_from=days.first, uploaded_to=days.last)


def period_words(days: Days, date_of: DateOf) -> str:
    verb = "dated" if date_of is DateOf.PRINTED else "uploaded"
    if days.first == days.last:
        return f"{verb} {days.words} ({days.dates})"
    return f"{verb} in {days.words} ({days.dates})".replace("in this", "this").replace(
        "in last", "last"
    )
