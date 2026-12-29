# Google Sheets Tracker Synchronisation — Design

> **Status:** v1 · 2026-12-23 · Owner decisions D1 (Picker), Q2 (import + controlled write-back), Q3 (8 columns + hidden key). ADR-015, ADR-021.
> **Built** on 29 December 2026 (Day 6). Where this differs from v1 of the design, the text says so.
> **Goal:** keep the customer's existing tracker consistent with Mizan **without** giving Mizan unrestricted control of the spreadsheet.

## 1. Principles
1. **Least privilege:** OAuth `drive.file` + Google Picker. Mizan can reach only the one spreadsheet the user picked.
2. **Stable identity:** every tracker row Mizan knows about carries a hidden `mizan_case_id` (UUID). Rows are always found **by key**, never by a remembered row number (people sort, insert and delete rows).
3. **Field allow-list:** Mizan writes only to the cells it owns: `Status`, `Resolution`, `Decided by`, `Decided at`, and the key column. `Last follow-up` joins them when Mizan has follow-ups. Every other cell is read-only to Mizan. A **new** row also gets Vendor, Invoice No. and PO No.
4. **Human first:** write-back happens only after a recorded human decision (cleared / approved / approved with adjustment / held / rejected).
5. **Idempotent by construction:** updates set absolute values (re-applying them changes nothing); appends happen only after confirming the key is absent.
6. **Mizan is the system of record for decisions.** If Sheets is unavailable, the decision stays recorded and the case shows **"Sync pending"**.
7. **Everything audited:** connect, mapping, import, each write attempt and its result.

## 2. Tracker columns (Session 1, confirmed simulated)

| Tracker column (default header) | Mizan field | Imported | Written back |
|---|---|---|---|
| Vendor | vendor name | ✓ | — |
| Invoice No. | invoice number | ✓ | — |
| PO No. | PO number | ✓ | — |
| Discrepancy | description | ✓ | — |
| Responsible | assignee / team | ✓ | — (owned by people) |
| Status | case status | ✓ | ✓ |
| Last follow-up | last follow-up date | ✓ | later |
| Awaiting | waiting-on | ✓ | — |
| *(added)* Resolution | decision + reason (short) | — | ✓ |
| *(added)* Decided by / Decided at | approver, timestamp | — | ✓ |
| *(added, hidden)* `mizan_case_id` | case UUID | ✓ | ✓ (once) |

Headers are matched by name, case-insensitively, during **mapping** (step 3.2). If a required header is missing, Mizan names it and asks the admin to rename the column; there is no mapping screen in the MVP (ADR-028). The added columns are created only with the admin's confirmation, directly after the last header.

The headers are in row 1. A repeated header, and a column with values but no header, are named as problems too: a value could land in the wrong place.

**What Mizan writes.** Status: Cleared, Approved, Approved with adjustment, On hold or Rejected. Resolution: the same word, then the amount of an adjustment and the reason, on one line of at most 300 characters. Decided at: India time. Everything is sent as `RAW`, so Google stores `=IMPORTXML(...)` as text and never runs it.

## 3. Flows

### 3.1 Connect (admin, one time)
1. Admin clicks **Connect Google** → OAuth (PKCE, `state`) with scopes `openid email drive.file gmail.send` → refresh token encrypted at rest.
2. Admin opens **Google Picker** and selects the tracker spreadsheet (this grants `drive.file` access to that one file).
3. Admin picks the worksheet tab.

### 3.2 Map and prepare (admin, one time, confirmed)
1. Mizan reads the header row and matches it to the headers in §2. If any is missing, it lists them and stops.
2. Mizan shows exactly what it will add: the `Resolution`, `Decided by`, `Decided at` and hidden `mizan_case_id` columns. **Nothing is written until the admin confirms.**
3. On confirmation: look again (if the headers changed since the look, stop), then append the columns and hide the key column (one `batchUpdate`). Audit event `tracker.prepared`. One tracker is in use for each client; choosing another one replaces it.
4. The mapping is stored as `tracker_connections.column_map` (header name → column) plus a **header fingerprint**.

### 3.3 Link the rows (admin, repeatable)
**Cut by the owner (29 Dec):** rows are only linked to invoices that Mizan already has. No `imported_pending` cases.
1. Acquire the per-spreadsheet lock; read the header row and verify the fingerprint. If it has changed → stop with **"Tracker layout changed — re-map needed"** (no writes).
2. Read all rows in one `values.get`.
3. For each row:
   - **Has a key** → update the stored `tracker_rows` snapshot; link to its case. A key that stands twice, or isn't one of this client's cases, is **unclear**.
   - **No key** → normalise invoice number, vendor and PO number, and try to match an existing Mizan invoice (exact invoice number + vendor). If matched → link to that case. More than one fit, on either side, or another PO number → link none: **unclear**. If not → **not found**, and nothing is created. An invoice that matches has no case yet; it gets one with status `closed`, because the key is the case's id.
4. Write the new keys into the key column in **one batched update**. Audit event `tracker.linked` with counts (rows read, linked, not found, unclear). The page also shows the numbers of the unclear rows.
5. **Idempotent:** a second import finds the keys and creates nothing new.
6. Import never changes the customer's cells, apart from filling the key column for rows it has just linked.

### 3.4 Write-back (automatic after a human decision)
1. A decision is recorded → in the **same transaction**, enqueue job `sheets_writeback` with idempotency key `writeback:{record_id}:{attempt}`. The record is unique for each tracker and decision, and the attempt goes up with every Retry and every choice, so an older job does nothing. Without a connection or a tracker no record is made; **Send the missing decisions** on the Integrations page makes them later, for the last decision of each invoice.
2. The job takes the per-spreadsheet lock (`pg_advisory_xact_lock`), verifies the header fingerprint, and reads the whole tab in one answer. The tab is found by its number, so renaming it changes nothing.
3. **Find the row by `mizan_case_id`:**
   - **Found** → conflict check (step 4), then update **only** the allow-listed cells (`values.batchUpdate` with one range per cell).
   - **Not found, and the case originated in Mizan** (no tracker row yet) → if exactly one row without a key fits the invoice (as in 3.3), use it; if it is unclear, stop with `failed` and say so. Otherwise append **one** new row with the key. It goes directly below the table that starts at A1. Record `created_by_mizan = true`.
   - **Not found, but the row existed before** (a human deleted it) → **do not recreate it.** Mark sync `row_missing` and ask the user: leave it out, or add it again.
   - **Found twice** (a copied row), or **beside another invoice number** (somebody sorted only the columns they see, and the hidden key stayed behind) → `failed`, nothing written.
4. **Conflict check:** for each allow-listed cell, compare its current value with a baseline: the value Mizan last wrote (`tracker_rows.last_written_values`), or, if Mizan has never written that cell, the value seen at the last import (`tracker_rows.last_seen_values`). If the cell already holds the value Mizan is about to write, treat it as written, not as a conflict. If a person changed it since → don't overwrite. Mark `conflict` and show both values; a user resolves it ("keep sheet value" or "overwrite with Mizan value"), and the choice is audited. While there is a conflict, none of the cells is written. A choice counts only for the values that were shown: if the cell has changed again, there is a new conflict. A value that an earlier decision of the same invoice would have written isn't a conflict, because the answer to that write may have been lost.
5. **Success** → store the written values and a timestamp; audit `tracker.written` with the names of the columns, not their values. No row number is stored.
6. **A known limit:** Google can't check the key and write in one step. If a person sorts, inserts or deletes rows in the moment between Mizan's reading and writing (normally less than a second), the values can land in a neighbouring row. Mizan doesn't notice it.

### 3.5 Failure handling and retries

| Situation | Behaviour |
|---|---|
| 429 / 5xx / timeout | Job retried with backoff (1, 2, 4… s, capped), max 5 attempts. The page shows the reason meanwhile; then `failed`; case shows **Sync pending — failed**, with a retry button |
| Response lost after a successful write | Retry re-reads the row by key: an update re-applies the same values (no change); an append is skipped because the key now exists. **No duplicate rows** |
| 401 (token expired; 7-day Testing limit) | One token refresh; if that fails → `needs_reconnect`; banner on the Integrations page |
| 403 / 404 (access removed, file deleted) | `failed` with "Re-select the tracker"; no retry loop |
| Header layout changed | `paused` until re-mapped; no writes |
| Two decisions on the same case in quick succession | The per-spreadsheet lock serialises them; the later decision's job writes the latest state, and the older record becomes `superseded` |
| Disconnected | Decisions work as without a tracker; nothing is queued |

## 4. Data model (see `docs/DATA_MODEL.md`)
- `oauth_credentials` (one for each client: account, encrypted refresh token, status ∈ {connected, needs_reconnect, disconnected}), `oauth_states` (used once, for ten minutes, by the session that started it)
- `tracker_connections` (spreadsheet_id, spreadsheet_name, sheet_id, sheet_title, column_map, header_fingerprint, status ∈ {ready, paused}, prepared_by, prepared_at, replaced_at)
- `tracker_rows` (connection_id, case_id, UNIQUE together; last_seen_values, last_written_values, created_by_mizan, linked_at)
- `sheet_sync_records` (connection_id, case_id, **decision_id**, UNIQUE(connection, decision); status ∈ {queued, written, failed, conflict, row_missing, left_out, paused, needs_reconnect, superseded}, reason, attempt, conflicts, choice, written_at)
- `integration_calls` (one row per Google API call: operation, status, latency, request ID)

## 5. Tests (acceptance)
In `backend/tests/test_google_connection.py`, `test_tracker.py` and `test_sync.py`, with a pretend Google that keeps the sheet in memory. Number 11 is still open.

1. Re-import twice → no new cases or keys on the second run.
2. Write-back after a decision updates only allow-listed cells; a non-allow-listed cell is unchanged (assert by reading it back).
3. A sorted or moved row is still found by key.
4. A lost response (simulated) → retry produces exactly one row and the same values.
5. 429 ×2 → success; 429 ×6 → `failed`, decision still recorded, "Sync pending" shown.
6. A human-edited Status cell → `conflict`, not overwritten.
7. A deleted row → `row_missing`, not recreated.
8. Header renamed → `paused`, no writes.
9. No write-back job can be created for a case without a recorded decision (DB constraint + API test).
10. Lost response where the cell already holds the intended value → recorded as written, no conflict.
11. ✋ Live evidence against the test tracker: before/after screenshots and audit rows in `docs/evidence/`.

## 6. Interview explanation (short)
"Mizan finds tracker rows by a hidden ID, never by position. It writes only to the cells it owns, and only after a human decision. Every write either sets an absolute value or appends after checking the ID is absent, so retries can't duplicate anything. If someone edits a Mizan-owned cell, Mizan stops and asks rather than overwriting. If Google is down, the decision is still safe in Mizan and the sync shows as pending."
