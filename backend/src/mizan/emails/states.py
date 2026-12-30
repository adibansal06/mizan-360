"""The words for an email's way: writing → draft → confirmed → queued → sending → sent, or failed or
unknown."""

from enum import StrEnum


class EmailState(StrEnum):
    WRITING = "writing"  # the AI is asked
    DRAFT = "draft"
    CONFIRMED = "confirmed"
    QUEUED = "queued"  # a person has pressed Send, and Gmail hasn't been called
    SENDING = "sending"  # saved before Gmail is called, so whoever finds it can't know the end
    SENT = "sent"
    FAILED = "failed"  # it wasn't sent
    UNKNOWN = "unknown"  # it may have been sent. Only a person can find out


# A person may change it. That takes the confirmation away.
EDITABLE = (EmailState.DRAFT, EmailState.CONFIRMED, EmailState.FAILED)


class Request(StrEnum):
    """The one thing that the vendor is asked for."""

    EXPLAIN = "explain"
    CORRECTED_INVOICE = "corrected_invoice"
    CREDIT_NOTE = "credit_note"


class TemplateBecause(StrEnum):
    AI_UNAVAILABLE = "ai_unavailable"
    AI_NOT_CONFIGURED = "ai_not_configured"
    BUDGET_EXCEEDED = "budget_exceeded"
    CHECK_FAILED = "check_failed"  # two texts in a row said something that isn't allowed
