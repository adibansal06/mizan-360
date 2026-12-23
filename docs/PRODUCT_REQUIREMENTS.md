# Product Requirements — Mizan 360 MVP

> **Status:** v1 draft for owner review · 2026-12-23. Based on the consolidated discovery record (`docs/discovery/discovery-summary.md`) and owner decisions D1–D4. Architecture: `docs/ARCHITECTURE.md`. Rules: `docs/RECONCILIATION_POLICY.md`.
> Items marked **⚠ owner to confirm** depend on the open questions in §6.

## 1. Users
- **AP Executive (clerk):** primary user; investigates and recommends.
- **Finance Manager (manager):** approves held invoices and exceptions; edits policy.
- **Admin:** users, integrations, policy.
- Procurement and warehouse are external "waiting on" parties, not users.

## 2. MVP scope

### P0 — must work end to end (owner's priority order)

| # | Capability | Acceptance criteria (summary; each has automated tests unless ✋) |
|---|---|---|
| 1 | **Ingestion and extraction:** upload PDF/JPG/PNG invoices, POs, GRNs; schema-validated LLM extraction; field-level page + evidence; derived confidence; correction with history | Invalid/spoofed/oversize files rejected · every critical field has page + evidence or a null reason · unverified critical field blocks matching · corrections keep the original + audit · extraction eval v1 and v2 recorded |
| 2 | **PO/GRN linking and two-/three-way matching:** exact-ID linking, per-line mode, cumulative accepted quantities, multiple GRNs, explanations | Scenario tests for every M2/M3/REL case in `docs/edge-cases.md` · missing GRN → `INCOMPLETE` · replay reproduces stored outcome · gold reconciliation eval 50/50 |
| 3 | **Configurable reconciliation rules:** versioned policies, focused settings screen, protected rules | Only manager/admin can save · invalid values rejected · quantity relaxation requires reason + confirmation · new version doesn't change existing results · every result shows threshold + policy version |
| 4 | **Exceptions with ownership and resolution tracking:** case per mismatched invoice; assignee (person or team); "waiting on"; last/next follow-up; activity history; active vs waiting time | Case shows who acts next and what we're waiting for · every status/assignment change audited · waiting time computed from "waiting on" periods · "my open cases" filter |
| 5 | **Revised invoices and duplicates:** supersession links; hard duplicates held, soft duplicates reviewed; clearing needs a reason | Revised invoice re-reconciled; original kept as superseded · duplicate never auto-approved · clearing without a reason → rejected |
| 6 | **Human approval and audit:** approve / approve-with-adjustment (human-entered amount) / hold / reject; separation of duties; append-only audit | Corrector can't approve · proposal can't be synced as payable · every material action has an audit event |
| 7 | **Google Sheets tracker connection:** OAuth + Google Picker (selected file only); import tracker rows; ⚠ write back status of decided cases | Picker-selected file only (`drive.file`) · import is idempotent (re-import makes no duplicates) · 429/5xx retried with backoff, failures visible · ⚠ write-back: only decided cases, one row per case even on retry |
| 8 | **Operational dashboard:** counts and lists from real records: incoming, exceptions by type, pending by owner, awaiting approval, cleared | Every number matches a direct database count (test) · synthetic-data banner |
| X | **Platform:** login with roles, Docker, CI, public deployment, LLM/embedding call logging (latency, tokens, cost), error counts, PII-masked logs | Per ARCHITECTURE §2 and §8 |

### ⚠ Proposed P0 additions — owner to confirm (see §6 Q1)

| Capability | Why it's proposed as P0 |
|---|---|
| **Evidence-backed AI investigation** (hybrid RAG on pgvector, citations, insufficient-evidence path) | Your AI-necessity score (2/2) relies on "evidence retrieval and evidence-backed explanations"; Session 1 asked to "immediately see what is wrong and the supporting evidence" |
| **Vendor email: draft → edit → confirm → send** (Gmail) | The agreed metric stops the clock when "a correct vendor email draft is ready"; without drafting, the metric measures something Mizan doesn't help with |

### P1 — if time allows
Ask Mizan (catalogue queries, read-only), vendor profile page, Ops page beyond basic counts, policy diff view, automatic follow-up reminders.

### P2 — deferred (stated in limitations)
Writing to TallyPrime; supplier-portal ingestion; credit-note arithmetic; multi-currency and unit conversion; payments or bank details of any kind; multi-tenancy; Ask Mizan narrative answers; reply tracking for emails.

## 3. Non-functional requirements
Security (server-side permissions, no secrets in repo, encrypted OAuth tokens, PII-masked logs, upload validation) · reliability (idempotent jobs and integrations, retries with backoff, visible failures) · explainability (every outcome shows rule, values, threshold, policy version) · honesty (synthetic data labelled; no invented numbers).

## 4. Confirmed vs assumed
All P0 items 1–8 trace to **confirmed (simulated)** findings or **owner decisions**. Assumptions inside them are listed in `RECONCILIATION_POLICY.md` and §6 below.

## 5. Out of scope (explicit)
Mizan never pays, never stores bank details, never writes to Tally, never sends an email or writes to Sheets without a recorded human action.

## 6. Open questions (business rules and scope)

| # | Question | Recommendation | Blocks |
|---|---|---|---|
| Q1 | Are **AI investigation** and **vendor email drafting/sending** P0? | **Yes, both:** the metric and the AI-necessity score depend on them; Ask Mizan stays P1 | Day 7 plan |
| Q2 | Tracker: **import only**, or also **write back** the status of decided cases? | **Write back.** The tracker going stale is the customer's #2 pain; import alone doesn't fix it. Write-back is also the guardrailed external action that shows idempotency | Day 6 |
| Q3 | What exact **columns** does the existing tracker have, and may Mizan add rows/columns (e.g. a hidden key column)? | Use the 8 columns from Session 1 + one hidden key column | Day 6 mapping |
| Q4 | For a **fully matched** invoice: does it need Finance Manager approval in Mizan, or does the AP Executive mark it "cleared for approval" (approval then happens in the existing finance process)? | AP Executive marks it cleared; the Finance Manager approves only held invoices and exceptions | Approval rules |
| Q5 | Is there an **amount threshold** above which the Finance Manager must review even small issues? | No threshold in the MVP (all held invoices → FM) | Approval rules |
| Q6 | **Freight / packing / other charges** on the invoice but not on the PO: hold, review, or allow? | `NEEDS_REVIEW` | Rule set |
| Q7 | **Partial invoices** (billing less than received): allowed? | Allowed | Rule set |
| Q8 | **Soft-duplicate** criteria: amount within ±1% and dates within 7 days? | Accept as defaults (configurable) | Rule set |
| Q9 | **Rounding** convention: half-up per line, totals from rounded lines? | Accept | Rule set |
| Q10 | **Credit notes:** attach to the case as evidence only (no arithmetic) in the MVP? | Yes | Scope |
| Q11 | **Follow-up reminders:** manual (Mizan shows "follow-up due"), no automatic emails? | Manual in MVP | Scope |
