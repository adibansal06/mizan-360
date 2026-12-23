# Product Requirements — Mizan 360 MVP

> **Status:** v2 · **approved scope** · 2026-12-23. Sources: discovery (`docs/discovery/discovery-summary.md`), owner decisions D1–D4 and Q1–Q11 (`docs/discovery/session-2a-2026-12-23.md`, addendum). Rules: `docs/RECONCILIATION_POLICY.md` · Sync: `docs/SHEETS_SYNC.md` · Data: `docs/DATA_MODEL.md` · Architecture: `docs/ARCHITECTURE.md`.

## 1. Users and permissions
- **AP Executive (clerk):** ingests, corrects, investigates, assigns and follows up, drafts and sends confirmed emails, **clears fully matched invoices**, clears suspected duplicates with a reason.
- **Finance Manager (manager):** decides **all held invoices** regardless of amount (no threshold); edits policies; cannot clear or approve an invoice on which they corrected a critical field (the same applies to the AP Executive).
- **Admin:** users, Google connection, policies.
- Procurement, warehouse, supplier: external "waiting on" parties (not users).

## 2. The one workflow (what the demo shows)
Supplier invoice arrives → upload → AI extraction with evidence → link PO and GRNs → deterministic two/three-way matching under the active policy → if matched: AP clears it → if not: a case opens with owner and "waiting on" → **AI investigation** explains what's wrong, with cited evidence and what's missing → **AI drafts a vendor email** → AP edits and explicitly confirms → sent via Gmail → Finance Manager decides → decision written back to the **existing Google Sheets tracker** (controlled) → everything in the audit history; dashboard shows the state.

## 3. P0 scope (approved) with acceptance criteria

| # | Capability | Acceptance criteria (automated tests unless ✋) |
|---|---|---|
| 1 | **Ingestion + AI extraction** (PDF/JPG/PNG; invoice, PO, GRN, credit note) | Spoofed/oversize/encrypted files rejected · each critical field has page + evidence, or a null reason · derived confidence; unverified critical fields block matching · corrections keep the original + audit · extraction eval v1 and v2 recorded |
| 2 | **PO/GRN linking + two/three-way reconciliation** | Every M2/M3/REL case in `docs/edge-cases.md` has a scenario test · multiple GRNs and cumulative accepted quantities · partial invoices allowed · missing GRN → `INCOMPLETE` · extra charges not on the PO → review · replay = stored outcome · gold reconciliation eval 50/50 |
| 3 | **Deterministic matching with configurable policies** (settings screen) | Only manager/admin can save · validation rejects invalid values · protected rules not editable · quantity relaxation needs reason + second confirmation · new version doesn't alter existing results · every result shows threshold + policy version |
| 4 | **Evidence-backed AI investigation** (hybrid RAG on pgvector) | Output separates facts (cited) / rule result (by code) / interpretation / missing information / recommended action · validator catches fake citations and ungrounded numbers · insufficient evidence → says so · retrieval eval (lexical vs vector vs hybrid) recorded · investigation answer eval recorded |
| 5 | **Exception ownership, status and manual follow-ups** | Case shows assignee, waiting-on, last/next follow-up · every change is a `case_event` · active vs waiting time computed · "my open cases" and "follow-up due" lists |
| 6 | **Vendor email drafting with human approval** | Draft generated only from verified discrepancy data · numbers in the body match the case (check) · edit → explicit confirm (hash) → send via Gmail · no auto-send · allow-list in non-production · timeout after send → `unknown`, no retry · sent message ID + case in audit · `email_draft` eval: each draft from the eval cases scored against the §4 checklist (discrepancy type/line, amounts and quantities, references, correct request, correct vendor) plus "every number in the body exists in the case data"; reported per version alongside the other suites |
| 7 | **Duplicates + revised invoices** | Hard duplicate → hold, blocked when confirmed · soft duplicate (same supplier, ±1%, ≤ 7 days, plus number/PO signals) → review; cleared only with a reason · revised invoice supersedes and links; original kept; revision re-reconciled · credit notes attached as evidence only |
| 8 | **Human approval + complete audit history** | AP clears only matched invoices · all held invoices → Finance Manager · corrector ≠ approver: a user who corrected any critical field (quantities, prices, amounts, PO number, GSTIN) gets a rejection when clearing or approving that invoice, even if it now matches; a different user with the right role succeeds · adjustment = human-entered amount + reason + basis (proposal never synced as payable) · append-only audit for every material action |
| 9 | **Google Sheets import + controlled write-back** | All tests in `docs/SHEETS_SYNC.md` §5: Picker-selected file only; re-import makes no duplicates; only allow-listed cells written; found by hidden key; lost response → no duplicate; conflict → not overwritten; deleted row → not recreated; failure → "Sync pending", decision safe |
| 10 | **Operational dashboard + policy settings screen** | Dashboard counts = direct DB counts (test): incoming, by status, exceptions by type, pending by owner, follow-ups due, awaiting decision, cleared, sync pending · synthetic-data banner |
| X | **Platform** | Login + roles; Docker; CI on every push; public URL; LLM/embedding call logs (latency, tokens, estimated cost); error counts; PII-masked logs |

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

## 5. P1 (only if all P0 acceptance checks pass)
Ask Mizan (catalogue queries, read-only), vendor profile page, policy diff view, automatic follow-up reminders.

## 6. Out of scope (explicit)
Writing to TallyPrime · supplier-portal ingestion · credit-note arithmetic · automatic email sending · reply tracking · payments or bank details of any kind · currency/unit conversion · multi-tenancy · Ask Mizan narrative answers.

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
| Q8 | Soft duplicates | Same supplier, ±1%, ≤ 7 days, plus number/PO signals; configurable; review, not reject |
| Q9 | Rounding | Half-up per line; ₹1 total tolerance configurable |
| Q10 | Credit notes | Attached as evidence; no automatic changes |
| Q11 | Follow-ups | Manual; dates, contact, waiting-on, history recorded |

## 8. Still needs real-world validation (not blockers)
Volumes and times; typical tolerances; whether real teams use Sheets/Gmail vs Excel/Outlook; the metric is a simulated measurement.
