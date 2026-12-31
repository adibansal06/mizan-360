# Data Model — MVP (v2, 2026-12-24)

> Canonical table list after discovery. Detail and rationale: `docs/ARCHITECTURE.md` §4 and the feature sections; rules: `docs/RECONCILIATION_POLICY.md`; sync: `docs/SHEETS_SYNC.md`.
> **Conventions:** UUID primary keys · `timestamptz` · money `NUMERIC(18,2)` · quantities `NUMERIC(18,4)` · values read from a document plain `NUMERIC`, so Postgres never rounds a printed price such as 0.1250 · currency `CHAR(3)` · status columns with CHECK constraints · `org_id` on **every** client-owned table, child tables included (see Client isolation) · `audit_events` append-only (no UPDATE/DELETE grant).

## Client isolation (ADR-023)

A client is a row in `orgs`. Every client-owned table, including child tables such as `po_lines` and `extracted_fields`, has:

1. `org_id uuid NOT NULL` → `orgs(id)`, filled by default from the current client setting.
2. Row-level security (RLS) with one policy for reads and writes: `org_id = NULLIF(current_setting('app.org_id', true), '')::uuid`. The `NULLIF` matters: on a reused connection the setting is an empty string, not NULL, and the cast would fail.
3. Links to other client-owned tables that include the client: `(org_id, document_id) → documents(org_id, id)`. Postgres foreign keys ignore RLS, so a plain link could point at another client's row. Each parent therefore has `UNIQUE (org_id, id)`.
4. Business keys unique **per client**: `UNIQUE (org_id, …)`.

**Exceptions.** A test lists these with the reason and fails on any other table without isolation.

| Table | Why it has no standard policy | What protects it |
|---|---|---|
| `orgs`, `users`, `api_clients`, `api_usage` | Read before the client is known (login, key check). Usernames stay unique across all clients, so login needs no client picker | Explicit `org_id` filter wherever they are listed, with a test; `api_usage` is reached only through its client app |
| `alembic_version` | Shared reference data, nothing about a client | — |
| `sessions`, `login_attempts` | No client data; a session belongs to a user | Looked up only by hash |
| `jobs` | One worker serves every client | `org_id NOT NULL`; the worker sets the client from the job before running it; explicit filter wherever they are listed |
| `audit_events`, `error_events` | Some are written before the client is known (failed login), so `org_id` can be null | Two RLS policies. Read: only the current client's rows. Add: when no client is set, any row; when one is set, only that client's. So rows with no client can't be read in the app, only by the database owner. An audit row's user must belong to the same client: `(org_id, actor_user_id) → users(org_id, id)` |

**Changes to the Day 1 tables (migration 0004, before the first deployment):** `users` and `audit_events` already have `org_id`. `jobs` gets `org_id`, filled in for existing rows, then `NOT NULL`; its unique key becomes `(org_id, idempotency_key)`. `error_events` gets a nullable `org_id`. `users` gets `UNIQUE (org_id, id)`, so other tables can link to a user of the same client; `audit_events` now does. The migration stops if jobs exist and there isn't exactly one client to give them to.

**Later migrations:** call `isolate("table")` from `mizan/migrations/isolation.py` right after `op.create_table()`. It does steps 1 and 2 and adds `UNIQUE (org_id, id)`. Links (step 3) and business keys (step 4) are written by hand; `backend/tests/test_isolation.py` reads the real database and fails if a table or a link is missing its part.

## Entity relationships (core)

```mermaid
erDiagram
  VENDOR ||--o{ VENDOR_IDENTIFIER : has
  VENDOR ||--o{ PURCHASE_ORDER : supplies
  PURCHASE_ORDER ||--o{ PO_LINE : contains
  PURCHASE_ORDER ||--o{ GOODS_RECEIPT : received_by
  GOODS_RECEIPT ||--o{ GRN_LINE : contains
  PO_LINE ||--o{ GRN_LINE : accepted_against
  VENDOR ||--o{ INVOICE : bills
  INVOICE ||--o{ INVOICE_LINE : contains
  INVOICE }o--o| PURCHASE_ORDER : references
  INVOICE |o--o| INVOICE : supersedes
  DOCUMENT ||--o| INVOICE : source_of
  INVOICE ||--o{ RECONCILIATION_RUN : evaluated_by
  RULE_CONFIG ||--o{ RECONCILIATION_RUN : applied_in
  RECONCILIATION_RUN ||--o{ DISCREPANCY : finds
  INVOICE ||--o{ CASE : raises
  CASE ||--o{ CASE_EVENT : history
  CASE ||--o{ INVESTIGATION : investigated_by
  CASE ||--o{ EMAIL_MESSAGE : communicates
  CASE ||--o{ APPROVAL : decided_by
  CASE ||--o| TRACKER_ROW : mirrored_in
  APPROVAL ||--o{ SHEET_SYNC_RECORD : synced_by
```

## Tables by domain

| Domain | Table | Key columns (new or changed after discovery in **bold**) |
|---|---|---|
| Identity | `orgs`, `users`, `sessions`, `login_attempts` | role ∈ {clerk, manager, admin}; username unique across clients; the app may change only `password_hash` (migration 0023) |
| Client apps (Day 8) | **`api_clients`**, **`api_usage`** | `api_clients`: org_id, name, key_prefix, key_hash UNIQUE, scopes text[], rate_limit_per_minute, created_by, last_used_at, revoked_at; Day 9 adds webhook_url and webhook_secret_encrypted. One key per row: to change a key, create a new client app and revoke the old one. `api_usage`: api_client_id, minute, request_count, PK(api_client_id, minute); used for both the rate limit and the request total |
| Documents | `documents`, `document_blobs`, `document_pages`, `jobs` | `documents`: file_name (only a label), byte_size, page_count, **document_number** and **vendor_name** (as printed; for the list and its search, empty until the document is read), **detected_type** (what the AI thinks it is), **type_chosen_by, type_chosen_at** (the person who settled a difference; until then the document has no order, receipt or invoice row), **vendor_id, vendor_linked_via** ∈ {gstin, person}, **vendor_linked_by** (only a person), **vendor_linked_at, vendor_link_reason** (the present link; `audit_events` keeps the earlier ones), **version** (goes up when the document is read, its type is chosen, a value is corrected or its vendor changes; a correction must name the version it is based on); `document_blobs`: the original file; `document_pages`: page_no, text (in reading order), **text_source** ∈ {file, ocr} (`ocr`: read from the picture of a scan, can be wrong, and is never sent to the AI), **turned** ∈ {0, 90, 180, 270} (degrees clockwise that Mizan turned a scan to read it; words and image are those of the turned page; migration 0020), words (jsonb: each word with its position, in the order of the file), image; the app can't change or delete blobs and pages. doc_type ∈ {invoice, purchase_order, goods_receipt, **credit_note**, policy, other}; UNIQUE(org_id, sha256), so a client is never linked to another client's copy of the same file; failure_reason, a fixed code, set only and always when status is `failed`; **withdrawn_at, withdrawn_by, withdraw_reason** (Day 5, ADR-031; all null unless the document is withdrawn), with `(org_id, withdrawn_by) → users(org_id, id)`; **jobs.org_id**, UNIQUE(org_id, idempotency_key) |
| Extraction | `extraction_runs`, `extracted_fields`, `extracted_lines`, `field_corrections` | run: one answer of the AI, exactly as it came, with input_hash and problems (null if usable). Field: raw_text, value, page_no, evidence, confidence ∈ {verified, plausible, low, missing}, problem (why it isn't verified, or why it is missing), needs_check. Line: kind ∈ {line, charge}, evidence, cells jsonb with the same parts per cell; values are strings. **`field_corrections`** (migration 0010): document_id, run_id, extracted_line_id (null for a header field), name, action ∈ {confirm, correct, not_printed}, old_value, new_value, found_on_page (is the new value in the document's text?), reason (required if the value changes), corrected_by, document_version (the version it made; the highest counts). The app can't change or delete any of these |
| Vendors | `vendors`, `vendor_identifiers`, `vendor_aliases`, `vendor_contacts` (Day 7) | `vendors`: name (as first printed), status ∈ {unverified, confirmed}, confirmed_by, confirmed_at, confirm_reason. Identifier: kind ∈ {gstin, pan}, UNIQUE(org_id, kind, value), so one company is never two vendors; the app can't change or delete one. An `unverified` vendor without documents is unused: hidden, until a document of the same company takes it over (audit `vendor.taken_over`). Alias: a name printed beside the vendor's GSTIN, and name_key, the form that is compared. Suggestions aren't stored |
| Procurement | `purchase_orders`, `po_lines`, `goods_receipts`, `grn_lines`, `invoices`, `invoice_lines` | `purchase_orders`, `goods_receipts` and `invoices`: one per document, with run_id; **the document number isn't unique**, so if two orders share one, a person decides. Each line links to its `extracted_lines` row, which says what is verified. po_line.receipt_required (null if the order doesn't say); grn_line.accepted_qty, rejected_qty; **invoices.supersedes_invoice_id, supersede_reason, status incl. `superseded`**; **invoices.supply_type ∈ {goods, service}**, null until a user marks it, with **supply_type_marked_by, supply_type_marked_at**; the link to that user includes the client: `(org_id, supply_type_marked_by) → users(org_id, id)`; used only when there is no valid PO (R3, assumption; ADR-030); **invoice_lines.line_kind ∈ {item, freight, packing, other_charge, discount, round_off}** |
| Policy | `rule_configs` | immutable versions, the highest is in use: **version**, UNIQUE(org_id, version); params jsonb, numbers as text (price_pct, price_abs, **line_abs** for `LINE_ARITHMETIC`, **total_abs** for `TOTALS`, both 1.00 rupee by default, qty_tol, **dup_amount_pct, dup_days**), **protected rules list (code constant, not editable)**, created_by, **is_system_default**, **reason**, **diff_from_previous**, activated_at. Table created on Day 3 with one default version per client; saving new versions comes on Day 5. A new setting is a new key with a default that keeps today's behaviour |
| Reconciliation | `reconciliation_runs`, `line_results`, `discrepancies` | The app can't change or delete any of these. run: invoice_id, **run_no** (the highest is current), rule_config_id, outcome, the limits used, snapshot jsonb + hash, engine_version, **not_checked** (rules that didn't run). line_results: mode, outcome (null without an order), ordered, accepted, invoiced, invoiced_before, both prices, receipts. discrepancy: rule_id or code, rule_version, line (null: the whole invoice), outcome, values, difference, limits, sentence |
| Cases | `cases`, **`case_events`**, `case_comments` | **assignee_user_id or assignee_team, waiting_on ∈ {none, supplier, procurement, warehouse, finance}, waiting_since, last_follow_up_at, next_follow_up_at, active_seconds, waiting_seconds**, status ∈ {open, investigating, waiting, ready_for_decision, decided, superseded, **withdrawn**, **imported_pending**}. Day 3 has invoice_id, UNIQUE(org_id, invoice_id), and only `open` and `decided`; the rest is added when it is used. Day 5 (migration 0012) adds `closed` and **closed_because** (reason codes): the invoice matched after waiting only for its vendor or for a missing check. It is no decision |
| Blank pages | `blank_pages` | document_id and page_no (linked to `document_pages`, unique), marked_by, created_at. A Finance Manager says that nothing is on an unreadable page. Migration 0014. The app can only add rows, and `document_pages` itself is never changed |
| Decisions | `approvals` | decision ∈ {**cleared**, approve_as_invoiced, approve_with_adjustment, hold, reject}; run_id and that run's **outcome** (linked together, so the checks can trust it); **reason** (required except for `cleared` and an adjustment); **invoice_total** and **approved_amount** (only if cleared or approved); **reason_code** ∈ {qty_short_received, price_above_po, awaiting_credit_note, other} and **basis** (only for an adjustment); at most one decision other than `hold` per invoice (unique index). Migration 0013: the database itself refuses to clear what doesn't match, to approve what matches or is on `HOLD`, and an amount that is not more than 0, above the total or with more than two decimals. Every decision has a case, also for an invoice that matches |
| Duplicates | **`duplicate_reviews`** | invoice_id, candidate_invoice_id, kind ∈ {hard, soft}, signals jsonb, status ∈ {open, confirmed_duplicate, cleared}, reason, reviewer |
| Retrieval | `text_chunks`, `chunk_embeddings` | Migration 0018. Only policy documents (`documents.doc_type` = `policy`). The app can't change or delete any of these. chunk: one section, with document_id, chunker_version, position, page_no, title, heading, text, document_version, valid_from, valid_to (null: no end), vendor_id (null: for every vendor), words (tsvector, made by the database); UNIQUE(org_id, document_id, chunker_version, position). Embedding: chunk_id, model, dimensions, text_format, text_hash, embedding vector(1024); UNIQUE(org_id, chunk_id, model, dimensions, text_format); only embeddings with the same model, size and format are compared |
| AI | `investigations` (migration 0019), `ask_sessions`, `ask_turns` (P1) | `investigations`: invoice_id, run_id (the result it explains), attempt, state ∈ {waiting, done, insufficient_evidence, unusable, failed}, error, evidence jsonb (GSTIN, PAN, email and phone masked), answer jsonb (as the AI gave it), checked jsonb (after the check, with what was left out and why), keyword_only, model, prompt_version, asked_by (null: a client app), asked_at, finished_at. UNIQUE(org_id, run_id). It decides nothing |
| Email (migration 0021) | `vendor_contacts`, `email_messages` | `vendor_contacts`: vendor_id, email (small letters), added_by/at, removed_by/at; one row in use for each address of a vendor. `email_messages`: invoice_id, run_id (the result it is about), contact_id, **reference** (UNIQUE for a client), request ∈ {explain, corrected_invoice, credit_note}, state ∈ {writing, draft, confirmed, queued, sending, sent, failed, unknown}, error, version, about jsonb (the facts, as they were), subject, text (the middle part), written_by ∈ {ai, template}, template_because, model, prompt_version; as confirmed: **recipient, body, sha256**, confirmed_by/at; sent_by, sending_at, sent_at, provider_message_id, settled_by/at. At most one unsent email for each result |
| Google | `oauth_credentials`, `oauth_states`, **`tracker_connections`**, **`tracker_rows`**, `sheet_sync_records`, `integration_calls` | see `docs/SHEETS_SYNC.md` §4. Migrations 0015 to 0017. The refresh token is encrypted (Fernet); an access token is never stored |
| Observability | `llm_calls`, `embedding_calls`, `error_events`, `audit_events` | latency, tokens, estimated cost, status; **org_id on all**. `llm_calls` is saved before the call with its highest possible cost (is_worst_case), then updated; it never holds the question or the answer. `embedding_calls` works the same way, with purpose ∈ {document, question} and the number of texts; both count towards the same budgets. Day 8 adds a nullable `api_client_id` to `documents`, `jobs`, `llm_calls`, `embedding_calls` and `audit_events` |

## Key invariants (enforced in DB and/or tested)
1. `approvals` for `cleared` only when the current run outcome is `MATCHED` or `MATCHED_WITHIN_TOLERANCE` and no open duplicate review exists.
2. `sheet_sync_records` require a decision of the same case (`decision_id`, linked together with `case_id`): no write-back without a decision. They are saved in the decision's transaction.
3. `email_messages`: every state after `draft` has the recipient, body, `sha256` and person of the confirmation, and a change clears them. Before `sending` the worker computes the hash again and compares.
4. A `superseded` invoice can't receive new approvals.
5. `rule_configs` rows are never updated after creation. A person saves a new version through `POST /api/v1/limits`.
6. `field_corrections` never delete or change the extracted original. The value in use is the latest correction, or else what was read, and `records.values_of()` is the only code that decides it. The order, receipt or invoice row and the number and name on the document are updated in the same transaction.
7. `tracker_rows` has at most one row for each case and tracker, and at most one tracker is in use for each client.
8. An `approvals` row that clears or approves an invoice is rejected if its user made any `field_corrections` entry, a confirmation included (assumption, policy §6), on a critical field (the trust gate's list: supplier GSTIN, invoice number, invoice date, PO reference, line quantity, price and amount, and totals) of that invoice, **its order or its receipts**, even if the current run outcome is `MATCHED`. Nor by an AP Executive if the result rests on a value that a person changed, nor by the person who confirmed the vendor while none of its invoices has been cleared or approved (`mizan/decisions.py`, tested).
9. A decision is saved only if a new check would use exactly what its result was based on. Both happen in one transaction that holds the client's `vendors.lock`, as every check, correction and vendor link does. A cleared or approved invoice is never checked again, and always counts for the others.
10. No query, link or unique key crosses clients (Client isolation, above).
11. The app's database role is not a superuser, has no `BYPASSRLS` and owns no tables; otherwise RLS would silently not apply. `/readyz` reports `failed` if this is untrue.
12. `approvals`, `field_corrections`, email confirmations and `rule_configs` always have a human user, never a client app. One exception: each client's default `rule_configs` version is marked as a system default and has no human author; every later version needs a person.
13. A job that ends as `failed`, including after a crash, also marks its document or investigation as failed.
14. Withdrawing is separate from the document's status, so Restore brings the earlier status back. The three withdrawal columns are all set or all null. Restore clears them; both the withdrawal and the restore, with their reasons, stay in `audit_events`.
15. A withdrawn document is never used for PO lookup, accepted or invoiced quantity, or duplicate checks, and a withdrawn invoice can't receive new `approvals` or `email_messages`.
16. A document can't be withdrawn when its invoice, or an invoice that uses this PO or GRN, has a `cleared`, `approve_as_invoiced`, `approve_with_adjustment` or `reject` decision, and a credit note can't after its case is decided. An invoice that was only counted in another invoice's decision can; that decision doesn't change (assumption, ADR-031).
17. Withdrawing a revised invoice makes the original count again, without its old decision. The revision can't be restored once the original has been decided again (assumption, ADR-031).
