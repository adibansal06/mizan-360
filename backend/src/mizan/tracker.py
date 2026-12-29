"""The customer's tracker, a Google Sheet (docs/SHEETS_SYNC.md): its layout, and which row belongs
to which case.

Every text from the sheet is data. It is compared and shown, never run, and never part of a prompt.
"""

import hashlib
import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import exists, func, select, text
from sqlalchemy.orm import Session

from mizan import vendors
from mizan.google import Tab, letters
from mizan.google_connection import Access
from mizan.models import (
    Case,
    Document,
    Invoice,
    ReconciliationRun,
    TrackerConnection,
    TrackerRow,
    User,
    Vendor,
    VendorAlias,
)
from mizan.reconciliation.invoice_numbers import normalised

# Our name for a column -> its header (SHEETS_SYNC §2).
PEOPLES = {
    "vendor": "Vendor", "number": "Invoice No.", "order": "PO No.", "discrepancy": "Discrepancy",
    "responsible": "Responsible", "status": "Status", "follow_up": "Last follow-up",
    "awaiting": "Awaiting",
}  # fmt: skip
ADDED = {
    "resolution": "Resolution", "decided_by": "Decided by", "decided_at": "Decided at",
    "key": "mizan_case_id",
}  # fmt: skip
# The only cells of a person's row that Mizan writes, beside the key. "Last follow-up" joins them
# when Mizan has follow-ups.
OURS = ("status", "resolution", "decided_by", "decided_at")


class LayoutChanged(Exception):
    """The headers aren't as the admin confirmed them, so a value could land in a wrong column."""


def lock(db: Session, spreadsheet_id: str) -> None:
    """Until the transaction ends, nobody else in Mizan writes to this spreadsheet. A decision never
    takes this lock, so it never waits for Google."""
    key = f"sheets_sync:{spreadsheet_id}"
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def in_use(db: Session) -> TrackerConnection | None:
    return db.scalar(
        select(TrackerConnection)
        .where(TrackerConnection.replaced_at.is_(None))
        .execution_options(populate_existing=True)
    )


# ---- The layout ----


def _plain(header: str) -> str:
    return " ".join(header.split()).casefold()


@dataclass(frozen=True)
class Layout:
    columns: Mapping[str, int]  # our name -> the column, from 0
    width: int  # of the headers
    fingerprint: str
    missing: list[str]
    repeated: list[str]
    unnamed: list[str]  # letters of columns that have values, or neighbours, but no header

    @property
    def is_right(self) -> bool:
        return not (self.missing or self.repeated or self.unnamed)

    @property
    def will_add(self) -> list[str]:
        return [header for name, header in ADDED.items() if name not in self.columns]

    @property
    def already_there(self) -> list[str]:
        return [header for name, header in ADDED.items() if name in self.columns]


def layout_of(rows: Sequence[Sequence[str]]) -> Layout:
    """A column without a header is refused: Mizan's own columns could cover its values, and Google
    looks for the end of the table up to such a gap."""
    headers = [_plain(cell) for cell in rows[0]] if rows else []
    while headers and not headers[-1]:
        headers.pop()
    ours = {name: _plain(header) for name, header in (PEOPLES | ADDED).items()}
    times = Counter(headers)
    names = PEOPLES | ADDED
    widest = max((len(row) for row in rows), default=0)
    return Layout(
        columns={name: headers.index(plain) for name, plain in ours.items() if times[plain]},
        width=len(headers),
        fingerprint=hashlib.sha256(json.dumps(headers).encode()).hexdigest(),
        missing=[header for name, header in PEOPLES.items() if not times[ours[name]]],
        repeated=[names[name] for name, plain in ours.items() if times[plain] > 1],
        unnamed=[letters(n) for n in range(widest) if n >= len(headers) or not headers[n]],
    )


def prepare(
    access: Access, spreadsheet_id: str, tab: Tab, layout: Layout
) -> tuple[Mapping[str, int], str]:
    """Adds Mizan's columns behind the others and hides the key. Reads the headers again, so what is
    remembered is what is really there. Gives the columns and the fingerprint."""
    key = layout.columns.get("key")
    if key is None:
        key = layout.width + layout.will_add.index(ADDED["key"])
    access.do(
        "sheets.prepare",
        lambda google, token: google.add_columns(
            token, spreadsheet_id, tab, layout.width, layout.will_add, hide=key
        ),
    )
    now = layout_of(
        access.do(
            "sheets.read", lambda google, token: google.read(token, spreadsheet_id, tab.title)
        )
    )
    if not now.is_right or now.will_add:
        raise LayoutChanged
    return now.columns, now.fingerprint


def remember(
    db: Session, user: User, spreadsheet: tuple[str, str], tab: Tab, columns: Mapping[str, int],
    fingerprint: str,
) -> TrackerConnection:  # fmt: skip
    """The same worksheet stays the same connection, with everything Mizan knows about its rows."""
    spreadsheet_id, name = spreadsheet
    present = in_use(db)
    if present and (present.spreadsheet_id, present.sheet_id) != (spreadsheet_id, tab.sheet_id):
        present.replaced_at = func.now()
        db.flush()
        present = None
    connection = present or TrackerConnection(spreadsheet_id=spreadsheet_id, sheet_id=tab.sheet_id)
    connection.spreadsheet_name, connection.sheet_title = name, tab.title
    connection.column_map, connection.header_fingerprint = dict(columns), fingerprint
    connection.status, connection.prepared_by = "ready", user.id
    connection.prepared_at = func.now()
    db.add(connection)
    db.flush()
    return connection


# ---- The rows ----


@dataclass
class SheetRow:
    row: int  # from 0, and only good until the sheet is read again
    cells: Sequence[str]
    columns: Mapping[str, int]

    def get(self, name: str) -> str:
        column = self.columns[name]
        return self.cells[column] if column < len(self.cells) else ""

    @property
    def key(self) -> str:
        return self.get("key").strip()

    @property
    def case_id(self) -> UUID | None:
        return _uuid(self.key)

    def is_about(self, invoice: Invoice) -> bool:
        """The key alone isn't enough: whoever sorts only the columns that they see leaves the
        hidden key behind, beside another invoice."""
        return normalised(self.get("number")) == normalised(invoice.document_number or "")

    @property
    def ours(self) -> dict[str, str]:
        return {name: self.get(name) for name in OURS}


def read_rows(access: Access, connection: TrackerConnection) -> list[SheetRow]:
    """Every row with something in it, below the headers. Raises LayoutChanged. The tab is found by
    its number, because a person can rename it, and give its old name to another one."""
    _, tabs = access.do(
        "sheets.open", lambda google, token: google.open(token, connection.spreadsheet_id)
    )
    tab = next((tab for tab in tabs if tab.sheet_id == connection.sheet_id), None)
    if tab is None:
        raise LayoutChanged
    if tab.title != connection.sheet_title:
        connection.sheet_title = tab.title
    grid = access.do(
        "sheets.read",
        lambda google, token: google.read(token, connection.spreadsheet_id, connection.sheet_title),
    )
    if layout_of(grid).fingerprint != connection.header_fingerprint:
        raise LayoutChanged
    return [
        SheetRow(n, cells, connection.column_map)
        for n, cells in enumerate(grid)
        if n > 0 and any(cell.strip() for cell in cells)
    ]


@dataclass
class Fits:
    """Which rows without a key belong to which invoice."""

    linked: list[tuple[SheetRow, Invoice]] = field(default_factory=list)
    not_found: list[SheetRow] = field(default_factory=list)
    unclear: list[SheetRow] = field(default_factory=list)
    unclear_invoices: set[UUID] = field(default_factory=set)


def find_invoices(db: Session, rows: Sequence[SheetRow]) -> Fits:
    """The same invoice number, without case and punctuation, and the same vendor. If both name an
    order, it must be the same one. More than one fit, on either side, is no fit. A row that has a
    key takes its invoice, so no second row gets it."""
    fits = Fits()
    keys = {row.key for row in rows if row.key}
    open_rows = [row for row in rows if not row.key]
    wanted = {number for row in open_rows if (number := normalised(row.get("number")))}
    known = _invoices(db, wanted)
    taken = set(
        db.scalars(select(Case.invoice_id).where(Case.id.in_([k for k in map(_uuid, keys) if k])))
    )
    found: dict[int, list[Invoice]] = {}
    for row in open_rows:
        name = vendors.name_key(row.get("vendor"))
        found[row.row] = [
            invoice
            for invoice, names in known[normalised(row.get("number"))]
            if name and name in names
        ]
    times = Counter(invoice.id for each in found.values() for invoice in each)
    for row in open_rows:
        match found[row.row]:
            case []:
                fits.not_found.append(row)
            case [one] if times[one.id] == 1 and one.id not in taken and _same_order(row, one):
                fits.linked.append((row, one))
            case _:
                fits.unclear.append(row)
                fits.unclear_invoices |= {one.id for one in found[row.row]}
    return fits


def _same_order(row: SheetRow, invoice: Invoice) -> bool:
    ours, theirs = normalised(invoice.po_reference or ""), normalised(row.get("order"))
    return not ours or not theirs or ours == theirs


def _invoices(db: Session, wanted: set[str]) -> Mapping[str, list[tuple[Invoice, set[str]]]]:
    """By number, each with the names of its vendor. Only invoices that were checked."""
    found = defaultdict[str, list[tuple[Invoice, set[str]]]](list)
    checked = exists().where(ReconciliationRun.invoice_id == Invoice.id)
    rows = db.execute(
        select(Invoice, Document.vendor_id)
        .join(Document, Document.id == Invoice.document_id)
        .where(Invoice.document_number.is_not(None), checked)
        .order_by(Invoice.id)
    )
    for invoice, vendor_id in rows:
        if (number := normalised(invoice.document_number or "")) not in wanted:
            continue
        names = {vendors.name_key(invoice.vendor_name or "")}
        if vendor_id:
            names |= {vendors.name_key(db.get_one(Vendor, vendor_id).name or "")}
            names |= set(
                db.scalars(select(VendorAlias.name_key).where(VendorAlias.vendor_id == vendor_id))
            )
        found[number].append((invoice, names - {""}))
    return found


def _uuid(key: str) -> UUID | None:
    try:
        return UUID(key)
    except ValueError:
        return None


def give_cases(db: Session, org_id: UUID, invoices: Sequence[Invoice]) -> None:
    """The hidden key is the case's id, and an invoice that matches has none yet. It gets a closed
    one: nothing is open, and nobody has decided. In a short transaction of its own, because a
    decision waits for it."""
    vendors.lock(db, org_id)
    for invoice in invoices:
        if case_of(db, invoice) is None:
            db.add(Case(invoice_id=invoice.id, status="closed", closed_because=[]))
    db.commit()


def case_of(db: Session, invoice: Invoice) -> UUID | None:
    return db.scalar(select(Case.id).where(Case.invoice_id == invoice.id))


def row_of(db: Session, connection: TrackerConnection, case_id: UUID) -> TrackerRow | None:
    return db.scalar(
        select(TrackerRow)
        .where(TrackerRow.connection_id == connection.id, TrackerRow.case_id == case_id)
        .execution_options(populate_existing=True)
    )


# ---- Linking ----


@dataclass(frozen=True)
class Linked:
    read: int
    linked: int
    newly_linked: int
    not_found: int
    unclear_rows: list[int]  # as numbered in the sheet


def link(db: Session, access: Access, connection: TrackerConnection, org_id: UUID) -> Linked:
    """Writes the hidden key into each row that fits exactly one invoice, and remembers what stands
    in Mizan's own columns. No other cell is written. Safe to repeat: a row with a key keeps it.

    The first look only gives cases to invoices without one, before the tracker's lock."""
    give_cases(db, org_id, [i for _, i in find_invoices(db, read_rows(access, connection)).linked])
    lock(db, connection.spreadsheet_id)
    db.refresh(connection)
    rows = read_rows(access, connection)
    fits = find_invoices(db, rows)
    pairs = [(row, case) for row, one in fits.linked if (case := case_of(db, one))]
    if pairs:
        column = connection.column_map["key"]
        cells = {(row.row, column): str(case) for row, case in pairs}
        access.do(
            "sheets.write",
            lambda google, token: google.write(
                token, connection.spreadsheet_id, connection.sheet_title, cells
            ),
        )
    keys = Counter(row.key for row in rows if row.key)
    unclear = list(fits.unclear)
    already = 0
    for row in rows:
        if not row.key:
            continue
        case_id = _uuid(row.key)
        found = db.get(Case, case_id) if case_id else None
        is_ours = found and row.is_about(db.get_one(Invoice, found.invoice_id))
        if case_id is None or keys[row.key] > 1 or not is_ours:
            unclear.append(row)  # a copied row, a key that isn't ours, or beside another invoice
            continue
        already += 1
        if known := row_of(db, connection, case_id):
            known.last_seen_values = row.ours
        else:
            _add_row(db, connection, case_id, row.ours)
    for row, case in pairs:
        if known := row_of(db, connection, case):  # its key was deleted by a person
            known.last_seen_values, known.last_written_values = row.ours, {}
        else:
            _add_row(db, connection, case, row.ours)
    db.flush()
    return Linked(
        read=len(rows), linked=already + len(pairs), newly_linked=len(pairs),
        not_found=len(fits.not_found) + len(fits.linked) - len(pairs),
        unclear_rows=sorted(row.row + 1 for row in unclear),
    )  # fmt: skip


def _add_row(
    db: Session, connection: TrackerConnection, case_id: UUID, seen: Mapping[str, str]
) -> None:
    db.add(
        TrackerRow(
            connection_id=connection.id, case_id=case_id, last_seen_values=dict(seen),
            created_by_mizan=False,
        )
    )  # fmt: skip
