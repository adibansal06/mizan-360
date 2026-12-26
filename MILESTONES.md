# Milestones

> **Start of every work session:** read `ACTIVE_STATE.md` (where we are) → this file (what today must deliver) → `docs/PRODUCT_REQUIREMENTS.md` (acceptance criteria). Where they differ, PRODUCT_REQUIREMENTS and this file win.
> **End of every session:** tick what passed, link the evidence, update `ACTIVE_STATE.md`, commit.
> A milestone is **done** only when its acceptance checks pass; code existing isn't enough.

**Deadline:** 2 Jan 2027 · **Feature freeze:** core features at the end of Day 8; service extras at 13:00 on Day 9

| Day | Date | Milestone (what you can show afterwards) | Key acceptance checks | Status | Evidence |
|---|---|---|---|---|---|
| 0 | 23 Dec | Design approved; brief, discovery script, edge cases in repo; accounts ready | First commit pushed; Google spike works; API keys work | 🟡 In progress | First commit pushed: `9d206f5`; ADRs, `docs/discovery/` |
| 1 | 24 Dec | **Discovery 1 done; Discovery 2A (metric agreed) before any code.** Skeleton runs: login with roles, job queue, CI green | 401/403 tests; job retry/recovery tests; masking test; CI green | ✅ Done | Session 1 + 2A notes; metric agreed before code; job retry/recovery tests: `backend/tests/test_jobs.py`, `test_worker.py`; image and stack: `docker/smoke-test.sh`. Merged in PR #1 (`4482b06`), CI green |
| 2 | 25 Dec | **Discovery 2B (walkthrough + "before" timing).** Client isolation and the shared identity check (ADR-023, ADR-025), **before** the first deployment. App live on public URL. 70-case synthetic dataset, digital documents | A1–A3 checks (PRD §3a); G1, G2 (401); login works from a phone; pgvector on host; generator reproducible; no dev/eval leakage | 🟡 In progress | A1 (Day 1 tables): `backend/tests/test_isolation.py`, `test_database_role.py`; A3: `test_identity.py`, `test_policy.py`; hidden routes (A2): `test_openapi.py`; G1, G2 (401): `frontend/src/recovery.test.tsx`, `App.test.tsx`; page caching: `test_frontend.py`. **Deployment (checked by the owner, 25 Dec):** live at https://mizan.abansal.dev from `3f3bf00`, built on ARM; `/readyz` all ok, also after a reboot; login from a phone on mobile data works; login limit works per address; `mizan_app` can't delete from `audit_events`; a backup restored into a separate database. Files: `docker/smoke-test-prod.sh`, `docs/RUNBOOK.md`. **Dataset:** 70 synthetic case sets in `eval/datasets/ap_cases/`, digital documents; reproducible and no layout shared between dev and eval: `backend/tests/test_dataset.py`; coverage: `data/generators/coverage.py`. **Still open:** Discovery 2B, and the timing sets for it (dataset stage 3) |
| 3 | 26 Dec | **First full flow (digital PDFs):** upload → extract → three-way match → exception → human review. Outbound wrapper, `MIZAN_FAULT`, retry button. Baseline eval v1 | Demo works end to end; MISMATCH / INCOMPLETE fixtures pass; G3–G7, G9; `eval/results/extraction/v1.json` | ⬜ | |
| 4 | 27 Dec | Scan degradation added to the dataset, then OCR; corrections with audit; vendor linking; document indexing with one embedding model | Trust gate; name-only never auto-links; chunks keep page metadata; G2 (409), G7, G8 | ⬜ | |
| 5 | 28 Dec | Full two-way/three-way engine with explanations and replay · versioned policies with protected rules (API only) · revised-invoice supersession · duplicate review · **"mark as goods or service" action and screen** for invoices with no valid PO (R3, assumption) · **case ownership + follow-up** | ~25 scenario tests; replay = stored; concurrency test; gold eval 50/50; new policy version doesn't change old results; protected rules can't be disabled; waiting time computed; G9, G10 (with EXT-06: marking works in the UI, re-runs reconciliation and is refused for client apps); similar-number tests written first (REL-17, year-end, leading zeros) | ⬜ | |
| 6 | 29 Dec | Approvals (proposal-only adjustments) · Google OAuth + **Picker** + tracker import + **controlled write-back** (`docs/SHEETS_SYNC.md`). **Demo to mentor** | Corrector can't approve; AP clears only matched; re-import makes no duplicates; only allow-listed cells written; lost response → no duplicate; conflict not overwritten; 429 retry tests; G11 | ⬜ | |
| 7 | 30 Dec | Hybrid RAG investigation with citations + AI vendor email draft → confirm → Gmail send. **Mentor live trial** | Retrieval eval table (lexical, vector, hybrid); fake citation caught; no send without confirm; email_draft eval recorded; G12–G16 | ⬜ | |
| 8 | 31 Dec | Dashboard with System health section + policy settings form · **API keys, rate limits, usage per client app**. **Core feature freeze at end of day** | Dashboard numbers = direct DB counts; settings validation; A4, A5 | ⬜ | |
| 9 | 1 Jan | **Until 13:00:** webhooks, Apps Script client, OpenAPI polish, then **full freeze**. **After 13:00:** v2 eval after feedback; after-timing (impact); full-journey API test; restore test | A6–A8, G17; v1 vs v2 report; raw timings; fresh clone < 10 min | ⬜ | |
| 10 | 2 Jan | Submission pack: video (including two fallbacks), case study, runbook, limitations, eval report | Every number traceable; checklist complete | ⬜ | |

Legend: ⬜ not started · 🟡 in progress · ✅ done (evidence linked) · 🔴 blocked

`A` numbers are in `docs/PRODUCT_REQUIREMENTS.md` §3a and `G` numbers in §3b.

**If a day slips:** cut in this order, and record the cut here and in `ACTIVE_STATE.md`:
1. Webhooks (A6, G17). Polling already gives the same answer. **Checkpoint:** if A4 and A5 aren't passing by the end of Day 8, webhooks are cut.
2. Tracker import only links rows to invoices Mizan already has; it creates no `imported_pending` cases. Write-back stays.
3. The settings form edits only the price and total tolerances; the API keeps the rest.
4. OpenAPI polish stops at correct schemas, errors and the quick start.

**Never cut:** client isolation, provenance, trust gate, the matching engine and its tests, approvals and audit, email confirmation, safe Sheets writes, eval v1 and v2, the fallbacks of any feature that ships, deployment and CI.
