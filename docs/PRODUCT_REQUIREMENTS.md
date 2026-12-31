# Product Requirements — Mizan 360 MVP

> **Status:** v3 · **approved scope** · 2026-12-24 (v2 scope plus the API-first direction, §3a–§3c); on 26 Dec the owner added capabilities 11 and 12 and a new §3c. Mentor call of 24 Dec, reported by the owner: a production-minded AI service that other applications can use, with a simple but complete frontend, and graceful fallbacks as a priority.
> Sources: discovery (`docs/discovery/discovery-summary.md`), owner decisions D1–D4 and Q1–Q11 (`docs/discovery/session-2a-2026-12-23.md`, addendum). Rules: `docs/RECONCILIATION_POLICY.md` · Sync: `docs/SHEETS_SYNC.md` · Data: `docs/DATA_MODEL.md` · Architecture: `docs/ARCHITECTURE.md`.

## 1. Users and permissions
- **AP Executive (clerk):** ingests, corrects, investigates, assigns and follows up, drafts and sends confirmed emails, **clears fully matched invoices**, clears suspected duplicates with a reason, withdraws a wrong upload with a reason (assumption, §3 no. 12).
- **Finance Manager (manager):** decides **all held invoices** regardless of amount (no threshold); edits policies; can also withdraw a wrong upload (assumption); cannot clear or approve an invoice on which they corrected a critical field (the same applies to the AP Executive).
- **Admin:** users, Google connection, policies.
- **Client app (API key, from Day 8):** another program acting for one client organisation. It can upload documents, read results and request an investigation. It can **never** correct a field, withdraw or restore a document, clear, approve, send an email or change settings: those need a logged-in person.
- Procurement, warehouse, supplier: external "waiting on" parties (not users).

## 2. The one workflow (what the demo shows)
Supplier invoice arrives → upload → AI extraction with evidence → link PO and GRNs → deterministic two/three-way matching under the active policy → if matched: AP clears it → if not: a case opens with owner and "waiting on" → **AI investigation** explains what's wrong, with cited evidence and what's missing → **AI drafts a vendor email** → AP edits and explicitly confirms → sent via Gmail → Finance Manager decides → decision written back to the **existing Google Sheets tracker** (controlled) → everything in the audit history; dashboard shows the state.

## 3. P0 scope (approved) with acceptance criteria

| # | Capability | Acceptance criteria (automated tests unless ✋) |
|---|---|---|
| 1 | **Ingestion + AI extraction** (PDF/JPG/PNG; invoice, PO, GRN, credit note) | Spoofed/oversize/encrypted files rejected · each critical field has page + evidence, or a null reason · derived confidence; an unverified critical field can never give `MATCHED`; the other rules still run (R2) · corrections keep the original + audit · the same file uploaded again is not processed again: same type → "already uploaded"; different type → the existing document with a `type_mismatch` flag, and the person chooses · extraction eval v1 and v2 recorded |
| 2 | **PO/GRN linking + two/three-way reconciliation** | Every M2/M3/REL case in `docs/edge-cases.md` has a scenario test · multiple GRNs and cumulative accepted quantities · partial invoices allowed · missing GRN → `INCOMPLETE` · extra charges not on the PO → review · replay = stored outcome · gold reconciliation eval 50/50 |
| 3 | **Deterministic matching with configurable policies** (settings screen) | Only manager/admin can save · validation rejects invalid values · protected rules not editable · quantity relaxation needs reason + second confirmation · new version doesn't alter existing results · every result shows threshold + policy version · the matching code contains no limit; it receives the client's active policy as an input (from Day 3) · the same documents under two policy versions give different outcomes with no code change; two clients can have different limits |
| 4 | **Evidence-backed AI investigation** (hybrid RAG on pgvector) | Output separates facts (cited) / rule result (by code) / interpretation / missing information / recommended action · validator catches fake citations and ungrounded numbers · insufficient evidence → says so · retrieval eval (lexical vs vector vs hybrid) recorded · investigation answer eval recorded · the policy version is the one valid on the day of the check (ADR-033) |
| 5 | **Exception ownership, status and manual follow-ups** | Case shows assignee, waiting-on, last/next follow-up · every change is a `case_event` · active vs waiting time computed · "my open cases" and "follow-up due" lists |
| 6 | **Vendor email drafting with human approval** | Draft generated only from verified discrepancy data · numbers in the body match the case (check) · edit → explicit confirm (hash) → send via Gmail · no auto-send · only addresses that a Finance Manager saved and that are in `EMAIL_ALLOWED_RECIPIENTS` · timeout after send → `unknown`, no retry · sent message ID + case in audit · `email_draft` eval: each draft from the eval cases scored against the §4 checklist (discrepancy type/line, amounts and quantities, references, correct request, correct vendor) plus "every number in the body exists in the case data"; reported per version alongside the other suites |
| 7 | **Duplicates + revised invoices** | Hard duplicate → hold, blocked when confirmed · soft duplicate (same supplier, ±1%, ≤ 7 days, **and** the same PO or a similar invoice number; R4, assumption) → review; cleared only with a reason · revised invoice supersedes and links; original kept; revision re-reconciled · credit notes attached as evidence only |
| 8 | **Human approval + complete audit history** | AP clears only matched invoices · all held invoices → Finance Manager · corrector ≠ approver: a user who corrected any critical field (the trust gate's list: supplier GSTIN, invoice number, invoice date, PO reference, line quantity, price and amount, and totals) gets a rejection when clearing or approving that invoice, even if it now matches; a different user with the right role succeeds · adjustment = human-entered amount + reason + basis (proposal never synced as payable) · append-only audit for every material action |
| 9 | **Google Sheets import + controlled write-back** | All tests in `docs/SHEETS_SYNC.md` §5: Picker-selected file only; re-import makes no duplicates; only allow-listed cells written; found by hidden key; lost response → no duplicate; conflict → not overwritten; deleted row → not recreated; failure → "Sync pending", decision safe |
| 10 | **Operational dashboard + policy settings screen** | Dashboard counts = direct DB counts (test): incoming, by status, exceptions by type, pending by owner, follow-ups due, awaiting decision, cleared, sync pending · synthetic-data banner. **Built on Day 8** as Home (every invoice by who acts next, from one rule), the document list with the same rule as filters, the limits under Settings, and the Health page for the Admin. **Not built:** pending by owner and follow-ups due, because owner and follow-ups (no. 5) aren't built. **Settings doesn't include** forgotten passwords or adding users |
| 11 | **Find documents** (Day 3) | One list screen for invoices, purchase orders and goods receipts, using the paginated API; clicking a row opens the record · search by document number or vendor name (on Day 3 the name printed on the document; from Day 4 also the linked vendor); filter by document type and status; statuses that arrive on a later day join the filter on that day · search runs in the database, not in the browser: it finds a record that isn't on the first page, and never returns another client's record |
| 12 | **Withdraw a wrong upload** (Day 5; ADR-031, policy §4a) | AP Executive or Finance Manager withdraws an invoice, PO, GRN or credit note with a required reason; a client app gets 403 `human_required` · nothing is deleted; who, when and why are stored, plus an audit event; the list can still show withdrawn documents · a withdrawn document counts nowhere, and affected invoices are reconciled again (withdrawing the only GRN: `MATCHED` → `INCOMPLETE (awaiting_receipt)`) · a withdrawn invoice can't be cleared, approved or emailed about; nothing is written to the tracker · 409 after a clear, approve or reject decision · **Restore**, also with a reason, reconciles again; uploading a withdrawn file again offers Restore · revised invoices, credit notes, open cases and quantities counted in another decision: policy §4a. *Assumptions:* who may withdraw, the refusal after a decision, and those further cases |
| X | **Platform** | Client isolation, public API and fallbacks (§3a–§3c); login + roles; Docker; CI on every push; public URL; LLM/embedding call logs (latency, tokens, estimated cost); error counts; PII-masked logs |

## 3a. API-first service (approved 24 Dec)

**Words used here.** A *client* is one customer organisation (`orgs`, `org_id`). A *client app* is a program that belongs to one client and calls the API with a key (`api_clients`).

| # | Requirement | Acceptance criteria (automated unless ✋) | Day |
|---|---|---|---|
| A1 | **Client isolation** | Another client's record returns 404, the same as one that doesn't exist · a query with no client set returns no rows · a record can't link to another client's record · the same file or job key works separately for two clients · a new table without isolation fails the build | 2, then every day |
| A2 | **One public API** under `/api/v1` | The frontend uses only documented endpoints · every route is in the OpenAPI file and in the route × caller test · one error format · lists are paginated · long work returns 202 and the caller polls the resource it created · **covers routes under `/api/v1` only.** Exceptions: the two hidden catch-all routes, `/api` and `/api/{path}`, which only return our JSON 404; `/api/v1/openapi.json`, which serves the API description itself; and `/readyz`, which has its own response format | 2, then every day |
| A3 | **One permission check for people and client apps** | A request with an `Authorization` header is never treated as a cookie login · human-only actions refuse every client app (403 `human_required`) | 2 |
| A4 | **API keys** | Shown once, stored only as a hash · limited to chosen scopes · a revoked key stops working on the next request · create and revoke are audited | 8 |
| A5 | **Rate limits and usage per client app** | Over the limit → 429 with `Retry-After` · another client app is unaffected · the console shows requests, AI calls and estimated cost, and these equal direct database sums | 8 |
| A6 | **Signed, retried webhooks** when a document or investigation finishes | Signature verifies, and a changed body fails · 5xx or timeout → retried, then `failed` · private or non-HTTPS addresses rejected · body holds IDs and status only · polling gives the same answer without a webhook | 9 |
| A7 | **Sample client: Google Sheets Apps Script** | ✋ From a sheet, using only the API key: send an invoice from Drive and read back its result · the key is in Script Properties, not in the code | 9 |
| A8 | **OpenAPI docs** | Each endpoint has a summary, scope, example and its real error responses · ✋ a quick start takes a new caller from key to first result | 9 |

## 3b. Graceful degradation (approved 24 Dec)

**Rule:** when something fails, Mizan keeps the work already done, says plainly what is unavailable, and offers the next step. **It never turns a failure into a pass**, a guess or an automatic approval. Each row ships on its day with its test, and it isn't done until it can be shown in the UI.

| ID | Failure | What Mizan does | What the user sees | Test | Day |
|---|---|---|---|---|---|
| G1 | The API is unreachable or returns an error; a page crashes | One shared error state; an error boundary keeps the menu alive | Plain message, request ID, **Try again** | Network error and 500 → error state; a component that throws → boundary | 2 |
| G2 | Session expired; someone else changed the record | 401 → login page, then back; 409 → reload the record, nothing overwritten | "Please log in again" / "This changed while you were editing" | 401 and 409 component tests | 2 (401), 4 (409) |
| G3 | AI provider times out, returns 429 or 5xx during extraction | The queue retries; then the document is `failed` with `ai_unavailable`. The original file is kept | "Couldn't read this automatically. Your file is safe" + **Retry** | Always-failing provider → `failed`, file still opens, Retry succeeds once the provider is back | 3 |
| G4 | AI budget reached | No call is made and nothing is retried automatically; reason `budget_exceeded` | "AI budget reached." Matching, decisions and existing results still work | Cap at 0 → no provider call; a manual decision still saves | 3 |
| G5 | AI returns output that breaks the schema | One corrected retry, then `failed:schema`; nothing half-read is saved | As G3 | Bad output twice → `failed`, no field rows | 3 |
| G6 | Worker crashes mid-job | The job runs again after its lease ends; if the last attempt crashes, its **document** is marked failed too | "Processing", then the result, or **Retry**. Never stuck forever | Kill on the last attempt → job and document both `failed`; Retry works | 3 |
| G7 | Low-confidence or missing critical field | Field flagged; the outcome can't be better than `NEEDS_REVIEW`; a worse one still wins and every reason is kept (R2) | Field highlighted with its page and reason; a person confirms or corrects it | An unverified critical field can never give `MATCHED` | 3 (basic), 4 |
| G8 | Unreadable scan | Fields stay empty with `illegible`; nothing invented | "This scan can't be read. It may be blurred or damaged. Upload a clearer copy." A page that was only scanned sideways or upside down is turned and read, and the page says so | Badly degraded fixture → no invented values, `NEEDS_REVIEW`; if no page can be read, `failed` with the same sentence | 4 |
| G9 | Goods receipt (GRN) missing | `INCOMPLETE (awaiting_receipt)`; never falls back to two-way; checked again when the GRN arrives | "Waiting for goods receipt" | M3-05, M3-06 | 3; re-check on 5 |
| G10 | Purchase order missing or not found | `HOLD (awaiting_classification)` until a user marks the invoice as goods or service (R3, assumption); then `HOLD (no_po_goods)` or `NEEDS_REVIEW (non_po_service)`, as in the policy | Which PO number was looked for, a request to mark the invoice as goods or service, and who has to act | EXT-06, REL-02, REL-08, REL-09 | 5 |
| G11 | Tracker can't be updated (429, 5xx, timeout, Google sign-in expired, layout changed, row edited or deleted) | The decision is already saved; sync state as in `docs/SHEETS_SYNC.md` §3.5 | "Decision saved. Sync pending", the reason, and **Retry** or **Reconnect** | `docs/SHEETS_SYNC.md` §5 | 6 |
| G12 | Embedding provider or vector search fails | Indexing is retried later and matching isn't blocked; investigation uses identifier and keyword search | "Keyword search only" label on the result | Embedding call fails → investigation still completes, label set | 7 |
| G13 | No evidence found | `insufficient_evidence` with what is missing; no guess | "Not enough evidence", the missing items, and the rule result | RAG-04 | 7 |
| G14 | AI is down during an investigation, or cites something that doesn't exist | The rule result is written by code, so it is still shown; unsupported claims are removed from the facts and listed as left out, with the reason | "AI explanation unavailable" + **Retry**; a person can still decide | Provider down → discrepancy visible, decision saves; planted fake citation caught | 7 |
| G15 | AI is down while drafting an email | A fixed template is filled from the case data by code; same edit, confirm and send steps | "Standard template used" | Provider down → draft whose numbers all exist in the case | 7 |
| G16 | Gmail fails | Before sending → `failed`, can be retried. Timeout or crash after sending started → `unknown`, **never resent automatically** | "The email wasn't sent" + **Send again**, or "We don't know whether this email was sent", the reference to look for, and **It was sent** / **It wasn't sent** | Connection error → `failed`; timeout → `unknown`; a job found already `sending` → `unknown`, no second send | 7 |
| G17 | Webhook receiver is down | Retried, then `failed`; the result can still be polled | "Delivery failed" + **Send again** | 500s → retried, then `failed`; the document result is unchanged | 9 |
| G18 | Ask Mizan: the AI is down, too slow, or today's questions are used up; the job crashes | Each step is saved when it is done. The question ends as `failed` after the second attempt; nothing is guessed | "The AI didn't answer" or "Today's questions are used up", what the tools had already found, and **Retry**. After 10 seconds in the queue: "still busy with other work". Policies found by words only: "Keyword search only" | AI down before the first and after the second step; worker killed between two steps; embeddings down; the day's limit doesn't stop the reading of a document | 9 |

**Showing it in the demo.** `call_external()` reads one setting, `MIZAN_FAULT` (for example `llm:timeout`, `embedding:500`, `google:429`), so any outside failure can be shown on request. The app refuses to start with it set when `APP_ENV=demo`, so these failures are shown locally or in the video, never on the public site.

## 3c. Frontend standard (updated by the owner, 26 Dec)
Every screen has loading, empty and error states built from the same shared components. No chart library: plain bars and one strip, always with the number in words. No animation. One simple shared style, built with the Tailwind we already have:

- **Menu** on the left, collapsing to a top menu on a phone. A page is in the menu only when it exists.
- **Look:** a light and a dark theme from the same named colours, cards, one blue for the main button, and one main button per screen. Until a person chooses a theme, the device's own setting counts.
- **Dashboard:** count cards at the top, always real database counts.
- **Tables** have search and filters. Amounts are right-aligned, in rupees with Indian grouping. Quantities are shown as units ("100 of 120"), not percentages.
- **Status badges:** green for matched, red for mismatch, amber for needs review and incomplete, grey for hold. Every badge also has words, so colour is never the only signal.
- **"Matched" never reads as "approved":** a matched invoice says "Matched, ready to clear".
- **No edit button on table rows.** Corrections happen on the document screen, beside the evidence, so the original value and the reason are kept.

## 4. Success metric (agreed) — and how it covers the AI features

**Primary:** median **active investigation time** per mismatched invoice, manual (Set A) vs Mizan (Set B), 5 cases each, similar complexity.

**The clock stops only when both are done:**
1. the decision recommendation and reason are recorded, **and**
2. a **correct vendor email draft** is ready (or "no email needed" is recorded).

So the measured task includes **understanding the discrepancy and producing the vendor email**, not just matching. In the Mizan condition the participant uses the AI investigation panel and the AI email draft; in the manual condition they work it out and write the email themselves.

**"Correct" is judged with the same checklist in both conditions** (scored per case):
- [ ] discrepancy correctly identified (type and line)
- [ ] amounts and quantities correct
- [ ] invoice/PO/GRN references correct
- [ ] the right request (revised invoice / credit note / clarification / no email)
- [ ] addressed to the right vendor

A case only counts as finished when all boxes are ticked. Time spent fixing a wrong AI draft **counts** toward Mizan's time.

**Safety checks (non-negotiable):** 0 discrepancies missed · 0 incorrect invoices marked matched.
**Recorded separately:** waiting time; AI investigation citation validity and email factual accuracy on the eval set (`eval/` suites).
**Target:** ≥ 50% reduction (goal, not result). **Limitation:** the owner is the participant (simulated measurement), n = 5 per condition.

## 5. P1 (not planned before 2 Jan)
Vendor profile page, policy diff view, automatic follow-up reminders, typing in a whole document by hand when AI extraction fails, more client settings, reopening a decided case. The time reserved for these goes to §3a and §3b (ADR-028). Ask Mizan was on this list until 30 Dec; the owner made it mandatory (ADR-034).

**More client settings, only when a real client asks:** limits per vendor, a small freight allowance, an approval amount threshold. The last two would change decisions Q6 and Q5 (§7), so they need the owner's decision first.

## 6. Out of scope (explicit)
Writing to TallyPrime · supplier-portal ingestion · credit-note arithmetic · automatic email sending · reply tracking · payments or bank details of any kind · currency/unit conversion · client self-sign-up, billing and per-client branding (client *isolation* is in scope, §3a) · browser apps on other websites calling the API directly.

## 7. Decision log (resolved questions)

| # | Question | Decision |
|---|---|---|
| Q1 | AI investigation + email drafting P0? | **Yes, both** (email sent only after explicit confirmation; no auto-send) |
| Q2 | Tracker import only or write-back? | **Import + controlled write-back** (`docs/SHEETS_SYNC.md`) |
| Q3 | Tracker columns | 8 Session-1 columns + hidden stable key (+ Resolution / Decided by / Decided at with admin confirmation) |
| Q4 | Matched invoices | AP Executive clears; held → Finance Manager |
| Q5 | Amount threshold | None; all held invoices → Finance Manager |
| Q6 | Freight/packing not on PO | Review |
| Q7 | Partial invoices | Allowed; cumulative tracking prevents over-billing |
| Q8 | Soft duplicates | Same supplier, ±1%, ≤ 7 days, **and** the same PO or a similar invoice number (R4, assumption); configurable; review, not reject |
| Q9 | Rounding | Half-up per line; ₹1 total tolerance configurable |
| Q10 | Credit notes | Attached as evidence; no automatic changes |
| Q11 | Follow-ups | Manual; dates, contact, waiting-on, history recorded |
| M1 | Who uses Mizan? (24 Dec) | People through the console **and** other applications through the API; one API for both |
| M2 | Fallbacks (24 Dec) | Priority: §3b, each with a test and visible in the UI |
| M3 | Deadline (24 Dec) | Unchanged, 2 Jan 2027; made to fit by the simplifications in ADR-028 |
| R1 | Do superseded invoices count toward cumulative quantity? (24 Dec) | No; only the latest revision counts (ADR-030) |
| R2 | Which outcome wins when several apply? (24 Dec) | The worst, and every reason is kept: `HOLD`, `MISMATCH`, `INCOMPLETE`, `NEEDS_REVIEW`, `MATCHED_WITHIN_TOLERANCE`, `MATCHED`. The order is our design choice |
| R3 | How is an invoice with no valid PO classed as goods or service? (24 Dec) | **Assumption, until a real accounts payable person confirms it:** `HOLD` until a logged-in user marks it; Mizan never guesses. Goods stays `HOLD (no_po_goods)`; service becomes `NEEDS_REVIEW (non_po_service)` |
| R4 | Which signals make a soft duplicate? (24 Dec) | **Assumption, until a real accounts payable person confirms it:** same supplier, ±1% and ≤ 7 days, **and** at least one of: same PO, or similar invoice number (defined in policy §3) |
| E1 | Are invoice number and invoice date critical fields for the trust gate? (25 Dec) | Yes, as in ARCHITECTURE F3 |
| E2 | Invoice from an unconfirmed vendor? (25 Dec) | `NEEDS_REVIEW` until a human confirms the vendor |
| E3 | One or two expected outcomes per dataset case? (25 Dec) | Two: `gold` (perfect inputs) and `e2e` (the real file) |

## 8. Still needs real-world validation (not blockers)
Volumes and times; typical tolerances; whether real teams use Sheets/Gmail vs Excel/Outlook; the metric is a simulated measurement.
