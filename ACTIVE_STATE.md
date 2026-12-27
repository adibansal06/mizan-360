# Active State

> Hand-off note for the next work session. Update at the end of every session.

**Updated:** 2026-12-27 · **Live:** https://mizan.abansal.dev · **Day:** 3 in progress, parts 1 to 4 approved; first real AI readings done with Gemini and waiting for the owner's review; on branch `day-3-first-flow`; Day 2 is still open for Discovery 2B (merged to `main`: Day 1 in PR #1, `4482b06`; client isolation, identity check and error states in PR #2, `c68f279`; deployment files in PR #3, `3f3bf00`; deployment record in PR #4, `a8f32bb`; dataset stage 1 in PR #5, `37bc362`; the rest of the dataset in PR #6, `d271b71`) · **Deadline:** 2 Jan 2027
**Design baseline:** Technical Design v0.4.1 plus the v0.6 addendum (API-first, 24 Dec; the addendum wins), `docs/ARCHITECTURE.md`
**Repo:** https://github.com/adibansal06/mizan-360.git (branch `main`)

## Done
- Technical design approved (v0.4.1) with owner conditions recorded.
- Day 0–1 documents drafted: customer brief, discovery script, edge-case catalogue, decision records, compliance tracker, repo hygiene files (`.gitignore`, `.env.example`, `.gitattributes`).
- Repo initialised and first commit pushed to `main` (`9d206f5`); `.claude/settings.json` added.
- **Discovery Session 1 done** (23 Dec): [`docs/discovery/session-1-2026-12-23.md`](docs/discovery/session-1-2026-12-23.md). Show-don't-tell walkthrough not done; moved to Session 2B.
- **Discovery Session 2A done** (23 Dec, before any code): [`docs/discovery/session-2a-2026-12-23.md`](docs/discovery/session-2a-2026-12-23.md). Problem statement and metric agreed; hold rules confirmed; owner decisions D1–D4; scorecard 14/16.
- Owner decisions on Q1–Q11 recorded (addendum in session-2a notes): AI investigation + email drafting P0; tracker import + controlled write-back. Scope **approved**: `docs/PRODUCT_REQUIREMENTS.md` v2; sync design `docs/SHEETS_SYNC.md`; data model `docs/DATA_MODEL.md`; ADR-021, ADR-022.
- Consolidated: [`docs/discovery/discovery-summary.md`](docs/discovery/discovery-summary.md), [`docs/PRODUCT_REQUIREMENTS.md`](docs/PRODUCT_REQUIREMENTS.md), [`docs/RECONCILIATION_POLICY.md`](docs/RECONCILIATION_POLICY.md); ADR-015…020.
- **Day 1, commit 1 of 4 (backend base):** settings, masked JSON logs, error format, health checks, migration 0001, local Postgres on port 5433. CI runs backend checks and a secret scan on every push.
- **Day 1, commit 2 of 4 (login and roles):** sessions, CSRF, login rate limit, permission matrix, audit events, demo users, migration 0002.
- **Day 1, fixes after commit 2:** database errors log only the SQLSTATE and constraint name; failed logins limited per 15 min to 5 per username + IP, 20 per IP and 50 per username; TDD rule added to `CLAUDE.md`; `email_draft` eval suite added to the docs. 103 backend tests pass; CI green at `a06b68d`.
- **Day 1, commit 3 of 4 (job queue and worker):** `jobs` table (migration 0003), `mizan.jobs`, `python -m mizan.worker`, with retries, crash recovery and the late-worker check. No job types are registered yet; `ingest` comes with uploads. 157 backend tests pass. Run `alembic upgrade head` before using it locally.
- **Day 1, commit 4 of 4 (frontend shell, image, CI):** login page, app shell and logout; API types generated from `frontend/openapi.json`, with our real error format declared. One image runs the api, worker and migrations; `docker-compose.yml` runs the whole app. `docker/smoke-test.sh` checks the image and worker restarts, locally and in CI. CI green at `91743c9`; reviewed and approved.
- **Direction change (24 Dec mentor call, reported by the owner):** Mizan is an API-first service that other applications can use, with a simple console and graceful fallbacks as a priority. Deadline unchanged. Built so far: client isolation (A1, ADR-023) and the shared identity check (A3, ADR-025), both on Day 2. API keys, limits and webhooks are planned for Days 8–9. Requirements: PRODUCT_REQUIREMENTS §3a–§3c. Plan: `MILESTONES.md`. Decisions:
  - ADR-023: clients isolated by Postgres row-level security
  - ADR-024: one public API at `/api/v1` for the console and other applications
  - ADR-025: one identity check for users and client apps; client apps can't make decisions
  - ADR-026: failures degrade visibly and never become a pass
  - ADR-027: client apps, limits and webhooks built on what exists
  - ADR-028: what is simplified to keep 2 January
- **Hosting decided by the owner:** AWS EC2, Mumbai (ADR-029).
- **A2 exception added:** `/api/v1/openapi.json` isn't listed in the OpenAPI file, because it serves the API description itself. The "every route is documented" test must allow it.
- **Day 2, part A (client isolation, A1):** migration 0004, `scope_to_org()`, isolation helper for later tables, startup check of the database role, second demo client. Crash test written first; it failed because row-level security refused the old error insert. Run `alembic upgrade head`, then the seed, before using it locally.
- **Day 2, part A follow-up:** the owner reviewed and approved part A (`fd3e026`). The database role is now checked on every new connection, not only at startup, so a database that is down at startup and returns with an unsafe role is refused. New API test: each request runs as the logged-in user's client.
- **Day 2, part B (identity check, A3):** `Principal`, `current_principal` and `require()` work for people and client apps; any `Authorization` header means client app only. `find_client_app()` in `mizan/auth.py` accepts no key until Day 8. Three new permissions, the only ones an app can hold. Header test written first; it failed because a valid cookie still gave 200. A route that needs to know the person asks for `CurrentUser`.
- **Day 2, part C (error states: G1, and the 401 part of G2):** shared loading, empty and error states in `frontend/src/components/`; server errors (5xx) show their request ID. Error boundaries around the page and around the app. When a request fails with `not_logged_in`, `/auth/me` decides; an ended session goes to login ("Please log in again"), then back to the same address. Login, logout, an ended session and a login from another tab all clear the last user's data and stop their requests. `index.html` is sent with `Cache-Control: no-cache`. For new pages: load and save through `unwrap(api…)`, and use the shared states; `makeQueryClient()` holds the retry and session rules. Tests written first (15 of 29 frontend tests and 4 backend tests failed), and also checked in the built app with Chrome.
- **Day 2, part C follow-up:** the owner reviewed and approved part C (`73f092e`). After a deliberate logout, the next login starts on Home; an expired session and a first visit to a link still return to the page asked for.
- **Day 2, deployment files:** `docker-compose.prod.yml`, used on top of `docker-compose.yml`, for one t4g.small in Mumbai. Caddy provides HTTPS and is the only service that publishes ports; the api believes `X-Forwarded-For` only from Caddy. Nightly `docker/backup/backup.sh`; steps in [`docs/RUNBOOK.md`](docs/RUNBOOK.md). `docker/smoke-test-prod.sh` checks it all, including a restore, locally and in CI.
- **Day 2, first deployment (25 Dec, done and checked by the owner):** live at https://mizan.abansal.dev from `3f3bf00`, on a t4g.small in Mumbai; the image built on ARM.
  - `/readyz` is all ok, also after a server reboot. The four demo users exist. Login from a phone on mobile data worked.
  - The 6th wrong password for one username was refused, and the same username could still log in from the phone's different address. `mizan_app` has no `DELETE` right on `audit_events`.
  - A backup restored into a separate database on the server, with 4 users.
  - Memory after the reboot: 1196 of 1834 MB available; 2047 MB swap, unused.
  - The daily snapshot policy is enabled. The first scheduled nightly backup ran at 20:30 UTC on 25 Dec (02:00 IST on 26 Dec) and saved a 22K dump. **Not seen yet:** a snapshot.
  - The server has no SSH; connect with Session Manager. `docs/RUNBOOK.md` now matches the real server.
- **API pages settled:** `/docs` stays (Day 9 needs it); `/redoc` and `/docs/oauth2-redirect` are removed. A test fails if any other route is missing from the OpenAPI file.
- **Policy rulings decided by the owner (ADR-030, policy v3):** R1 superseded invoices, R2 worst outcome, R3 goods or service without a PO, R4 soft duplicates. R3 and R4 stay **assumptions** until a real accounts payable person confirms them; a role-played Session 2B doesn't count. Also decided: E1 trust-gate fields, E2 unconfirmed vendors, E3 two expected outcomes per dataset case.
- **`docs/edge-cases.md` replaced with the corrected v2** (95 cases with REL-17 and REL-18; 99 since 26 Dec, with REL-19 to REL-22), aligned with policy v3.
- **Day 2, test dataset, stage 1 of 3:** the first 10 dev case sets (`289a55b`), reviewed and approved by the owner. They unblock Day 3.
- **Day 2, test dataset, stage 2 of 3 (`1e97a94`, reviewed and approved by the owner):** all 70 case sets, 20 dev (`D01`–`D20`) and 50 eval (`E01`–`E50`), digital PDFs only. D01–D10 are unchanged. The expected outcomes are written by hand in `data/generators/cases_dev.py` and `cases_eval.py`; `backend/tests/test_dataset.py` checks the printed numbers against them, each set alone and all 70 together. `python -m generators.coverage` reports the coverage and fails if a rule isn't met. 13 flag and reason names aren't in the policy yet; `manifest.json` lists them as provisional.
- **Day 2, test dataset, stage 3 of 3:** timing sets A and B, five case sets each, in `eval/datasets/timing/`. They are outside the 70 and don't count in coverage or accuracy scores. **Spoilers:** the owner is the person being timed and shouldn't open `answers.json`, `data/generators/cases_timing.py` or the diff that adds them before both sessions are done. `backend/tests/test_timing_sets.py` checks them without saying what is wrong. **The dataset is complete** for digital documents; scans come on Day 4. One PR covers stages 2 and 3 and the plan update.
- **Plan updated by the owner (26 Dec, docs only):** find documents (Day 3) and withdraw a wrong upload (Day 5, ADR-031) added; new frontend style (PRD §3c); `rule_configs` moved from Day 5 to Day 3, so no limit is ever in the code; stage 2 questions settled in the catalogue, policy and ARCHITECTURE. The mentor saw samples of our own layouts and replied "these are good" (COMPLIANCE R2).
- **Day 3, part 1 of 4 (upload, store, find; no AI):** migration 0005, `/api/v1/documents` (upload, list with search, one document, original file, page image, retry), the `ingest` job, and `on_failed` and `retry()` in the queue. Tests: `test_documents.py`, `test_ingest.py`, `test_document_jobs.py`; `docker/smoke-test.sh` uploads a PDF in the real image. After `ingest` a document stays `processing`, because the AI step comes in part 2: **don't deploy before that**. Run `alembic upgrade head` before using it locally.
- **Day 3, part 1 follow-up:** the owner reviewed and approved part 1 (`963570f`). Migration 0006 saves each page's words with their positions. Pages saved before it are removed and read again by the worker. Opening a PDF may use at most 512 MB, one at a time in the API.

- **Day 3, part 2 of 4 (read documents with AI), everything that works without a key:** migration 0007; `call_external()`, `MIZAN_FAULT`, the Anthropic provider and `ReplayProvider`; budgets and `llm_calls`; the extraction prompt, checks and saved readings; orders, receipts and invoices filled from them; `POST /documents/{id}/type`; G3, G4 and G5; the extraction eval (`eval/`). Run `alembic upgrade head` before using it locally: it also queues documents that were left `processing`. **Not done:** no real call was ever made, so the model isn't chosen (ADR-006a), and the prompt, the 60 s limit and the output limit are untested on a real model.
- **Day 3, part 3 of 4 (matching), everything that works without a key:** migration 0008; `rule_configs` with a default version per client; the pure `reconcile()`; stored runs, reasons and cases; the `reconcile` job; `GET /documents/{id}/result` and `POST /documents/{id}/decisions` (hold, reject). Tests: `test_engine.py`, `test_runs.py`, `test_decisions.py`. They use made-up answers from the dev gold files, never a real AI. Run `alembic upgrade head` before using it locally.
- **Day 3, parts 2 and 3:** reviewed and approved by the owner (27 Dec), with all eight assumptions of part 3 accepted for now.
- **Day 3, part 4 of 4 (the screens):** Documents, Upload, one document, and the result of an invoice with Hold and Reject. Shared parts are in `frontend/src/components/ui.tsx`, the API calls in `documents.ts`, all wording in `words.ts`, and amounts in `format.ts` (text only, never a JavaScript number; ESLint refuses `Number` and `parseFloat`). G3, G4, G5, G6, G7, G9, a missing key and a failed check are visible in plain words. Checked in Chrome at desktop and phone size and with a 6 times slower CPU, as a clerk and as a Finance Manager.
- **Local data without a key:** `uv run python -m tests.local_data` fills the first demo client from D01, D04, D05 and D13. **These readings are made up from the gold files, never an AI result.** `provider` and `model` say `made-up`, and so do the file names. It refuses `APP_ENV=demo` and isn't in the image.

- **Day 3, part 4:** reviewed and approved by the owner (27 Dec), with its three new assumptions. After a Retry, the waits are now as short as the first time.
- **Day 3, first real AI readings (27 Dec), with Google Gemini's free tier:** `mizan/gemini.py`, chosen with `LLM_PROVIDER=gemini`; the Anthropic adapter is unchanged. ADR-006a is **proposed**. The eval runner pauses between calls, stops at a daily limit and continues without asking again. The upload page asks for made-up documents only. **Free tier: send only synthetic documents.** Results are under "Latest eval results".

## Found in the first score, not fixed (the owner decides)
- **Long documents fail:** the order and invoice of D02 (34 rows each) were cut off twice at our own output limit. Gemini needs about 235 tokens per row; `TOKENS_PER_WORD` in `mizan/extraction/read.py` assumes about 130. They fail visibly and nothing is half saved.
- **The answer files don't list the buyer's name on purchase orders,** though it is printed in the letterhead. So the score calls 9 right values "invented, but VERIFIED".
- **D05's order was flagged without need:** Gemini quoted `₹` as `†`, so the totals weren't found on the page. The values were right.

## Found while checking the screens, not fixed
- **A file uploaded under the wrong type can't be changed by uploading it again.** The API lets a person choose the type only when the AI saw a different type. Otherwise the screen says how it was saved and links to it. **Owner, 27 Dec: leave it. Withdraw (Day 5) must allow the same file to be uploaded again under another type.**
- **The document list shows "Read" for an invoice with a mismatch,** so nobody can see from the list which invoices need work. **Day 5,** together with the "my open cases" list.
- **EXT-09 (owner, 27 Dec): a GSTIN is never repaired.** The catalogue says so now, but the dataset's hand-written expected flags for two scoring cases still say `repaired`. Change them to `invalid_gstin` before the outcome scorer (Day 5).

## Still open in Day 3
The owner can't pay for the Anthropic API now, so Gemini's free tier is used.
- **Part 2:** the owner reviews the first score and decides ADR-006a. Then tune on D01–D20.
- **Part 3:** the baseline: commit and freeze the prompt, then run E01–E50 once → `eval/results/extraction/v1.json`, plus 5 dev documents replayed in CI from stored answers. Don't open E01–E50 before or after.

## Next (in order)
1. Owner, 27 Dec: check that the first disk snapshot exists (EC2 → Snapshots).
2. Owner + Claude: **Discovery Session 2B** on Day 2: walkthrough + "before" timing (Set A, `eval/datasets/timing/set-a`) with synthetic documents. If a real accounts payable person takes part, also confirm who may withdraw a document and the refusal after a decision (ADR-031), R3 (goods or service without a PO) and R4 (soft-duplicate signals, including "similar number"), that PO numbers are unique within a client, and that a price **below** the order price counts the same as one above it. A role-played session doesn't count, so they would stay assumptions.
3. Owner: Day 0 accounts: Google Cloud project per ARCHITECTURE F11 checklist (add Google Picker API key), spend-capped API keys.
4. Owner: review the first score and ADR-006a. Then Claude Code: the open work of parts 2 and 3 (see "Still open in Day 3"), and the pull request.
   - **Day 4:** `vendor_confirmed()` in `mizan/reconciliation/runs.py` always says no. Vendor linking replaces it.
   - **Day 5:** the outcome scorer must compare **reasons and flags** as well as outcomes, because some cases have two problems with the same outcome. Also add the other triggers for a new check, including **after a reject**: today other invoices on the order are only checked again when the next document arrives.
   - **Day 6, before any clear or approve exists: a trap that can pay twice.** `_earlier()` in `mizan/reconciliation/runs.py` chooses "earlier" invoices by invoice date. An invoice dated 10 September is approved; then one dated 5 September arrives for the same goods. The new one doesn't count the approved one, because its date is later, and the approved one is already decided. **From Day 6, a cleared or approved invoice always counts, whatever its date.** The first Day 6 test is exactly this case.
5. Claude Code, Day 5, written first, with the duplicate rule: unit tests for a **similar number and different POs** (REL-17), including the year-end case (REL-18: same number, 31 March and 1 April, different POs) and the leading-zero case (`INV-0045` and `INV-45`). Also, while the vendor is unconfirmed (policy §3):
   - **PO lookup:** one PO found (no `HOLD`, at best `NEEDS_REVIEW (vendor_unconfirmed)`, other rules still run), none found (no-valid-PO rules), another client's PO never found, and confirming the vendor re-runs reconciliation and gives `MISMATCH (vendor_po_mismatch)` for another vendor's PO.
   - **Duplicates:** an exact match against the suggested vendor is `NEEDS_REVIEW (possible_duplicate)`, then `HOLD (duplicate)` after confirmation; with no suggested vendor, the check runs after confirmation.
6. Check free disk space before Day 2–3 (local Docker); not urgent.

## Blockers / waiting on
- Google Cloud project, waiting on the owner ("Next" has the checklist).

## Open decisions
| ID | Decision | Status |
|---|---|---|
| O1 | Host | **Decided:** AWS EC2, Mumbai (ADR-029) |
| O2 | Default meaning of "purchase value" | Proposed: approved invoice totals |
| O3 | Sheets vendor-master import | Decide Day 6 |
| O4 | Existing tracker access | **Decided:** Google Picker + `drive.file` (ADR-015) |
| O5 | Exception ownership | **Decided:** in MVP (ADR-016) |
| O6 | Revised invoices / credit notes | **Decided:** supersession linking (ADR-017); credit notes → PRD §6 Q10 |
| Q1–Q11 | Scope and business-rule questions | **Decided** · `docs/PRODUCT_REQUIREMENTS.md` §7 |
| — | Policies | **Confirmed (simulated)** in Session 2A, except R3 and R4 (assumptions, ADR-030) → `docs/RECONCILIATION_POLICY.md` |

## Latest eval results
**Practice sets only, not Mizan's accuracy.** Extraction, D01–D10, `gemini-3.5-flash-lite`, prompt v1, 27 Dec: `eval/results/extraction/gemini-flash-lite-d01-d10.json`. 29 documents: 25 read, 2 need review, 2 failed (D02, too long). On the 27 that were read, all 974 printed values were right and all 88 rows were found. No really wrong value was marked as verified; the 9 that the file counts are gaps in our answer files. Baseline v1 on E01–E50 hasn't been run.
