"""Writes a person's decision into the tracker (docs/SHEETS_SYNC.md §3.4 and §3.5).

The decision and the wish to write it are saved together, and the worker writes it later, so a
decision never waits for Google. Every write sets a cell to a fixed value, or adds a row after
looking that its key isn't there, so doing it again changes nothing.
"""

from collections import defaultdict
from collections.abc import Mapping
from datetime import timedelta, timezone
from enum import StrEnum
from uuid import UUID

from sqlalchemy import Engine, func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session

from mizan import audit, google_connection, jobs, tracker
from mizan.decisions import Decision
from mizan.external import CallFailed
from mizan.google import Google
from mizan.google_connection import Access, Calls, NeedsReconnect
from mizan.jobs import ClaimedJob, TransientError
from mizan.models import Approval, Invoice, SheetSyncRecord, TrackerConnection, TrackerRow, User
from mizan.tracker import OURS, LayoutChanged, SheetRow

JOB = "sheets_writeback"
# Longer than all calls of one attempt, each at its time limit. It can also wait for another write
# to the same spreadsheet; if it is overtaken then, the second run finds what the first has written.
LEASE = timedelta(minutes=5)
INDIA = timezone(timedelta(hours=5, minutes=30))
LONGEST = 300  # of a resolution


class SyncStatus(StrEnum):
    QUEUED = "queued"
    WRITTEN = "written"
    FAILED = "failed"
    CONFLICT = "conflict"
    ROW_MISSING = "row_missing"
    LEFT_OUT = "left_out"
    PAUSED = "paused"
    NEEDS_RECONNECT = "needs_reconnect"
    SUPERSEDED = "superseded"  # by a later decision, or another tracker


class Choice(StrEnum):
    KEEP_TRACKER = "keep_tracker"
    USE_MIZAN = "use_mizan"
    LEAVE_OUT = "leave_out"
    ADD_AGAIN = "add_again"


CHOICES = {
    SyncStatus.CONFLICT: (Choice.KEEP_TRACKER, Choice.USE_MIZAN),
    SyncStatus.ROW_MISSING: (Choice.LEAVE_OUT, Choice.ADD_AGAIN),
}
# Nothing was written, and trying again can help.
CAN_RETRY = (SyncStatus.FAILED, SyncStatus.PAUSED, SyncStatus.NEEDS_RECONNECT)

# Google's answers that trying again won't change, in words for the page.
_FAILED = {
    "no_access": "tracker_unreachable",
    "api_disabled": "google_api_disabled",
    "bad_client": "google_client_refused",
}

STATUS_WORDS = {
    Decision.CLEARED: "Cleared",
    Decision.APPROVE_AS_INVOICED: "Approved",
    Decision.APPROVE_WITH_ADJUSTMENT: "Approved with adjustment",
    Decision.HOLD: "On hold",
    Decision.REJECT: "Rejected",
}


# ---- Asking for a write ----


def queue(
    db: Session, org_id: UUID, connection: TrackerConnection, decision: Approval,
    choice: Choice | None = None,
) -> SheetSyncRecord:  # fmt: skip
    """In the caller's transaction. A record that is queued has exactly one job, and that job knows
    its attempt number, so an older one does nothing."""
    record = db.scalar(
        select(SheetSyncRecord)
        .where(
            SheetSyncRecord.connection_id == connection.id,
            SheetSyncRecord.decision_id == decision.id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if record is None:
        record = SheetSyncRecord(
            connection_id=connection.id, case_id=decision.case_id, decision_id=decision.id,
            attempt=0,
        )  # fmt: skip
        db.add(record)
    record.status, record.reason, record.choice = SyncStatus.QUEUED, None, choice
    record.attempt += 1
    record.updated_at = func.now()
    db.flush()
    payload = {"record_id": str(record.id), "attempt": record.attempt}
    key = f"writeback:{record.id}:{record.attempt}"
    jobs.enqueue(db, JOB, payload, org_id=org_id, key=key)
    return record


def after_decision(db: Session, org_id: UUID, decision: Approval) -> None:
    """Only the database is asked. Without a connection or a tracker there is nothing to do."""
    connection = tracker.in_use(db)
    if connection and google_connection.current(db):
        queue(db, org_id, connection, decision)


def of(db: Session, decision_id: UUID, *, lock: bool = False) -> SheetSyncRecord | None:
    """This decision's record for the tracker in use."""
    wanted = (
        select(SheetSyncRecord)
        .join(TrackerConnection, TrackerConnection.id == SheetSyncRecord.connection_id)
        .where(SheetSyncRecord.decision_id == decision_id, TrackerConnection.replaced_at.is_(None))
        .execution_options(populate_existing=True)
    )
    return db.scalar(wanted.with_for_update(of=SheetSyncRecord) if lock else wanted)


def missing(db: Session, connection: TrackerConnection) -> list[Approval]:
    """The last decision of each invoice, unless it is in the tracker or waits for a choice."""
    last = (
        select(Approval.id)
        .ext(distinct_on(Approval.invoice_id))
        .order_by(Approval.invoice_id, Approval.created_at.desc(), Approval.id.desc())
        .subquery()
    )
    return list(
        db.scalars(
            select(Approval)
            .join(last, last.c.id == Approval.id)
            .outerjoin(
                SheetSyncRecord,
                (SheetSyncRecord.decision_id == Approval.id)
                & (SheetSyncRecord.connection_id == connection.id),
            )
            .where(or_(SheetSyncRecord.id.is_(None), SheetSyncRecord.status.in_(CAN_RETRY)))
            .order_by(Approval.created_at, Approval.id)
        )
    )


def queue_missing(db: Session, org_id: UUID, connection: TrackerConnection) -> int:
    # Two clicks wait for each other here. A decision doesn't wait: it only refers to this row.
    db.refresh(connection, with_for_update={"key_share": True})
    found = missing(db, connection)
    for decision in found:
        queue(db, org_id, connection, decision)
    return len(found)


# ---- The worker ----


def write_back(db: Session, job: ClaimedJob, *, google: Google) -> None:
    record = _record(db, job)
    if record is None:
        return
    connection = db.get_one(TrackerConnection, record.connection_id)
    engine = db.get_bind()
    assert isinstance(engine, Engine)  # noqa: S101 - for the type checker
    calls = Calls(engine, job.org_id, google)
    # From here on nobody else in Mizan writes to this spreadsheet, so what we read stays true
    # unless a person changes it.
    tracker.lock(db, connection.spreadsheet_id)
    db.refresh(connection)
    if (record := _record(db, job)) is None:
        return  # another worker did it while we waited
    decision = db.get_one(Approval, record.decision_id)
    if connection.replaced_at or _last_decision(db, decision.invoice_id) != decision.id:
        _end(record, SyncStatus.SUPERSEDED)
    elif connection.status == "paused":
        _end(record, SyncStatus.PAUSED, "layout_changed")
    else:
        try:
            _write(db, record, decision, connection, Access(db, calls))
        except TransientError as exc:
            _remember_why(calls, record.id, exc.reason)
            raise
        except NeedsReconnect:
            _end(record, SyncStatus.NEEDS_RECONNECT, "needs_reconnect")
        except LayoutChanged:
            connection.status = "paused"
            _end(record, SyncStatus.PAUSED, "layout_changed")
        except CallFailed as exc:
            _end(record, SyncStatus.FAILED, _FAILED.get(exc.kind, "google_refused"))
    db.flush()


def _record(db: Session, job: ClaimedJob) -> SheetSyncRecord | None:
    """Null: this attempt is over, for example because a person has pressed Retry since."""
    found = db.scalars(
        select(SheetSyncRecord)
        .where(SheetSyncRecord.id == UUID(job.payload["record_id"]))
        .execution_options(populate_existing=True)
    ).one()
    is_ours = found.status == SyncStatus.QUEUED and found.attempt == job.payload["attempt"]
    return found if is_ours else None


def give_up(db: Session, job: ClaimedJob, reason: str) -> None:
    """After the last attempt. The decision stays, and a person can press Retry."""
    if record := _record(db, job):
        _end(record, SyncStatus.FAILED, reason)


def _end(record: SheetSyncRecord, status: SyncStatus, reason: str | None = None) -> None:
    record.status, record.reason, record.updated_at = status, reason, func.now()
    if status is not SyncStatus.CONFLICT:
        record.conflicts = None


def _remember_why(calls: Calls, record_id: UUID, reason: str) -> None:
    """In a transaction of its own, because this attempt's is undone. The page shows it while the
    queue waits for the next attempt."""
    with calls.session() as db:
        db.get_one(SheetSyncRecord, record_id).reason = reason
        db.commit()


def _last_decision(db: Session, invoice_id: UUID) -> UUID | None:
    return db.scalar(
        select(Approval.id)
        .where(Approval.invoice_id == invoice_id)
        .order_by(Approval.created_at.desc(), Approval.id.desc())
        .limit(1)
    )


def _write(
    db: Session, record: SheetSyncRecord, decision: Approval, connection: TrackerConnection,
    access: Access,
) -> None:  # fmt: skip
    rows = tracker.read_rows(access, connection)
    invoice = db.get_one(Invoice, decision.invoice_id)
    wanted = values_of(db, decision, invoice)
    known = tracker.row_of(db, connection, decision.case_id)
    ours = [row for row in rows if row.case_id == decision.case_id]
    if len(ours) > 1:
        return _end(record, SyncStatus.FAILED, "key_twice")
    row = ours[0] if ours else None
    if row is None and known and record.choice != Choice.ADD_AGAIN:
        return _end(record, SyncStatus.ROW_MISSING, "row_missing")  # a person has deleted it
    if row and not row.is_about(invoice):
        return _end(record, SyncStatus.FAILED, "row_differs")
    has_key = row is not None
    if row is None:
        fits = tracker.find_invoices(db, rows)
        if invoice.id in fits.unclear_invoices:
            return _end(record, SyncStatus.FAILED, "row_unclear")
        row = next((row for row, one in fits.linked if one.id == invoice.id), None)

    if row is None:
        _append(access, connection, invoice, decision, wanted)
        written, kept = wanted, dict[str, str]()
        by_mizan = True
    else:
        by_mizan = known is None and has_key and _was_written(row)
        conflicts = {
            name: row.get(name)
            for name, value in wanted.items()
            if row.get(name) not in {value, *_may_replace(db, decision, invoice, known, row,
                                                          has_key)[name]}
        }  # fmt: skip
        shown = {each["column"]: each["in_tracker"] for each in record.conflicts or []}
        titles = tracker.PEOPLES | tracker.ADDED
        # A choice counts only for the values that the person saw.
        if conflicts and not (
            record.choice and all(shown.get(titles[name]) == now for name, now in conflicts.items())
        ):
            record.choice = None
            record.conflicts = [
                {"column": titles[name], "in_tracker": now, "from_mizan": wanted[name]}
                for name, now in conflicts.items()
            ]
            return _end(record, SyncStatus.CONFLICT, "changed_in_tracker")
        kept = conflicts if record.choice == Choice.KEEP_TRACKER else {}
        written = {name: value for name, value in wanted.items() if name not in kept}
        cells = {
            (row.row, connection.column_map[name]): value
            for name, value in written.items()
            if row.get(name) != value  # it may be there from an attempt whose answer was lost
        }
        if not has_key:
            cells[row.row, connection.column_map["key"]] = str(decision.case_id)
        if cells:
            access.do(
                "sheets.write",
                lambda google, token: google.write(
                    token, connection.spreadsheet_id, connection.sheet_title, cells
                ),
            )

    if known is None:
        known = TrackerRow(
            connection_id=connection.id, case_id=decision.case_id, created_by_mizan=by_mizan,
            last_seen_values=row.ours if row else {}, last_written_values={},
        )  # fmt: skip
        db.add(known)
    # A kept value has now been seen, so a later decision may replace it.
    known.last_seen_values = {**known.last_seen_values, **kept}
    before = {k: v for k, v in known.last_written_values.items() if k not in kept}
    known.last_written_values = {**before, **written}
    record.written_at = func.now()
    _end(record, SyncStatus.WRITTEN)
    audit.record(
        db, "tracker.written", entity_type="invoice", entity_id=invoice.id, org_id=record.org_id,
        after={
            "decision_id": str(decision.id), "columns": sorted(written), "kept": sorted(kept),
            "new_row": row is None,
        },
    )  # fmt: skip
    return None


def _was_written(row: SheetRow) -> bool:
    """Linking writes only the key, so a value in Mizan's own columns comes from a decision."""
    return any(row.get(name) for name in ("resolution", "decided_by", "decided_at"))


def _may_replace(
    db: Session, decision: Approval, invoice: Invoice, known: TrackerRow | None, row: SheetRow,
    has_key: bool,
) -> Mapping[str, set[str]]:  # fmt: skip
    """What may stand in each cell without a person having changed it: what Mizan has written, or
    saw there when it linked the row. And what an earlier decision would have written: its answer
    may have been lost, so that Mizan doesn't know that it arrived."""
    allowed = defaultdict[str, set[str]](set)
    earlier = db.scalars(
        select(Approval).where(
            Approval.invoice_id == decision.invoice_id, Approval.id != decision.id
        )
    )
    for each in earlier:
        for name, value in values_of(db, each, invoice).items():
            allowed[name].add(value)
    for name in OURS:
        if known:
            seen = known.last_seen_values.get(name, "")
            allowed[name].add(known.last_written_values.get(name, seen))
        elif not (has_key and _was_written(row)):
            allowed[name].add(row.get(name))  # this is the first look at the row
    return allowed


def _append(
    access: Access, connection: TrackerConnection, invoice: Invoice, decision: Approval,
    wanted: Mapping[str, str],
) -> None:  # fmt: skip
    cells = {
        "vendor": invoice.vendor_name or "", "number": invoice.document_number or "",
        "order": invoice.po_reference or "", **wanted, "key": str(decision.case_id),
    }  # fmt: skip
    places = connection.column_map
    new: list[str | None] = [None] * (max(places.values()) + 1)
    for name, value in cells.items():
        new[places[name]] = value
    access.do(
        "sheets.append",
        lambda google, token: google.append(
            token, connection.spreadsheet_id, connection.sheet_title, new
        ),
    )


def values_of(db: Session, decision: Approval, invoice: Invoice) -> dict[str, str]:
    """The cells that a decision sets. Plain text: Google is told never to run it."""
    kind = Decision(decision.decision)
    words = STATUS_WORDS[kind]
    parts = [decision.basis, decision.reason]
    if kind is Decision.APPROVE_WITH_ADJUSTMENT:
        amount = f"{invoice.currency or ''} {decision.approved_amount:.2f}".strip()
        parts = [amount, *parts]
    said = ". ".join(" ".join(part.split()) for part in parts if part)
    resolution = f"{words}: {said}" if said else words
    if len(resolution) > LONGEST:
        resolution = resolution[: LONGEST - 1] + "…"
    return {
        "status": words,
        "resolution": resolution,
        "decided_by": db.get_one(User, decision.decided_by).display_name,
        "decided_at": decision.created_at.astimezone(INDIA).strftime("%d %b %Y, %H:%M"),
    }
