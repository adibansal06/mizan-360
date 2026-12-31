# Active State

> Hand-off note for the next work session. Update at the end of every session.

**Updated:** 2026-12-31 · **Live:** https://mizan.abansal.dev · **Day:** 9 in progress: Ask Mizan is on branch `day-9-ask-mizan`, waiting for the owner's review and pull request. Day 8: the dashboard is merged (PR #20, `7fafdc4`). Day 7: part 1, the policy search, is merged (PR #16, `93e0d3e`); part 2, the investigation, is merged (PR #17, `f17671c`); a fix from real use, turned pages, is merged (PR #18, `5af55f9`); part 3, the vendor email, is merged (PR #19, `502e993`). Day 6: Google Sheets is merged (PR #15, `58aad3f`). Day 5: part 1, all checks of the policy, is merged (PR #13, `0f7cae6`); part 2, clear and approve, is merged (PR #14, `e558552`). Day 4: the policy documents are merged (PR #8, `1659fc4`); part 2, vendor linking, is merged (PR #9, `3ddc886`); part 3, corrections, is merged (PR #10, `34fdd1c`); part 4, fewer needless flags, is merged (PR #11, `06b4ace`); part 5, scans and photos, is merged (PR #12, `d7899ee`); Day 3 is merged, with three items still open (below); Day 2 is still open for Discovery 2B (merged to `main`: Day 1 in PR #1, `4482b06`; client isolation, identity check and error states in PR #2, `c68f279`; deployment files in PR #3, `3f3bf00`; deployment record in PR #4, `a8f32bb`; dataset stage 1 in PR #5, `37bc362`; the rest of the dataset in PR #6, `d271b71`; Day 3 in PR #7, `0254936`) · **Deadline:** 2 Jan 2027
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
- **`docs/edge-cases.md` replaced with the corrected v2** (95 cases with REL-17 and REL-18; 99 since 26 Dec, with REL-19 to REL-22; 105 since 31 Dec, with ASK-05 to ASK-10), aligned with policy v3.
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
- **Day 3, first real AI readings (27 Dec), with Google Gemini's free tier:** `mizan/gemini.py`, chosen with `LLM_PROVIDER=gemini`; the Anthropic adapter is unchanged. The eval runner pauses between calls, stops at a daily limit and continues without asking again. The upload page asks for made-up documents only. **Free tier: send only synthetic documents.** Results are under "Latest eval results".

- **Day 3, after the owner's review of the first score (27 Dec):** ADR-006a **accepted**. More room for long answers (`TOKENS_PER_WORD` is 18), so D02 is read now. The generator lists the buyer's name on purchase orders in all 66 answer files; every PDF is byte-identical. The eval report has a `gold_hash` over the answer files only; `dataset_hash` covers documents and answers together. D01–D20 were read again.
- **Day 3, baseline v1 (27 Dec):** the owner had the D01–D20 score reviewed and passed. Then E01–E50 was run once, with the prompt, code and answer files frozen at `ed56a4d`. Totals are under "Latest eval results". The stored answers are in `eval/answers/extraction/v1/`: don't open them.

- **Day 4, policy documents (27 Dec; documents only, no indexing, no AI):** five PDFs, `manifest.json` and 15 search questions (8 dev, 7 eval) in `eval/datasets/policies/`, drawn by `data/generators/policies.py`. The active policy prints the default limits, and `backend/tests/test_policy_documents.py` fails if they differ from `DEFAULT_POLICY`. Policy version 1 is replaced and must never be cited (SEC-02). Only cite the supply agreement for V04. For the indexer: headings are 12 pt bold and numbered, a section never continues on the next page, and the line at the foot of each page is not content. **The embedding size is now 1024, not 768** (ADR-003); no provider is chosen.

- **Day 4, part 2 (vendors; no AI call, no new dependency):** migration 0009, `mizan/vendors.py`, `mizan/vendor_links.py`, engine version 2, and the vendor card on the pages of a document and a result (ADR-032, policy §3 and §6). A usable GSTIN links by itself, the same PAN or a similar name only suggests, another PAN is refused. A Finance Manager confirms a new vendor or a new GSTIN. `VENDOR_CONSISTENCY` runs, and no result is better than `NEEDS_REVIEW (checks_not_built)` until Day 5. The first failing test showed a perfect invoice as `MATCHED`. Clicked through in Chrome on an upgraded copy of the local database, also at phone size. Run `alembic upgrade head` with the worker stopped, then start the new worker: it links the documents that were already read.
- **Local data** now has 24 documents: also D20 (an order of another vendor), X01 (a new GSTIN of a known company) and X02 (no GSTIN). X01 and X02 are drawn by `backend/tests/extra_cases.py` and aren't part of the dataset.

- **Day 4, part 3 (corrections; no AI call, no new dependency):** migration 0010 (`field_corrections`, `documents.version`), `mizan/corrections.py`, `PATCH /documents/{id}/fields`, and the buttons on the document page (`frontend/src/components/Correct.tsx`).
  - What was read never changes. `records.values_of()` alone says which value counts; use it for every new reader.
  - Every undecided invoice of the old and the new order is checked again. Hold and reject are refused while a check of the order waits, or after it failed.
  - A corrected GSTIN looks for the vendor again. A value that isn't in the document's text is marked, and never gets into the vendors.
  - After the owner's review: the result names every changed value that can change it (critical fields, item code, goods or service), with what was read, what counts now, who and why, also when the new value is printed elsewhere on the page.
  - `records.who_settled_critical_fields()` is used by `mizan/decisions.py`: those people may not clear or approve that invoice.
  - Clicked through in Chrome at desktop and phone size, on a separate database. Run `alembic upgrade head` with the worker stopped, then start the new api and worker.

- **Day 4, part 4 (fewer needless flags; 18 Gemini calls, no new dependency, prompt unchanged):** a table row is proven by the page, not by the wording of the AI's quote; a description must be the whole printed cell; a number under the heading of another column is flagged. Causes and numbers: ADR-006a.
  - Practice sets H01–H06: `uv run --project ../backend python -m generators.practice` (from `data/`) redraws them. Eval splits `practice` (H01–H04) and `practice-exam` (H05–H06, totals only), tag `practice-h`, and `--max-calls`.
  - `test_damage.py` holds the known limits as numbers. They may go down, never up. It takes about 3 minutes.
  - **Approved by the owner (28 Dec),** with two more rules: an item code printed elsewhere, or a cut description that fits several rows, proves nothing. Exchanged rows are in `test_damage.py`; none passes.
  - **E01–E50 replayed once** with the new checks: 60 → 11 of 138 documents need a person (see "Latest eval results").

- **Day 4, part 5 (scans and photos; 10 Gemini calls, no new Python package in the app):** migration 0011 (`document_pages.text_source`), OCR in `mizan/pdf.py`, `mizan/pictures.py`, photo upload, and the notices on the document page. Why it is built this way: ADR-005.
  - **The AI never gets the OCR text.** `page_input()` in `mizan/extraction/read.py` is the only way to make its input. Keep it so, also for the search.
  - New failure reasons: `unreadable_scan` (G8's sentence, no Retry button) and `scan_failed` (with Retry). `no_text_layer` stays for older scans, with Retry.
  - `jobs.renew()` starts a job's lease again before each page. Pages that are saved aren't read twice.
  - Practice scans: `uv run --project ../backend python -m generators.scans` (from `data/`) redraws them. Eval split and tag `practice-scans`; the report now counts `critical_verified_but_wrong`. The generator uses Pillow, which comes with reportlab and isn't in our own list of development packages.
  - Not clicked through in a browser yet. Run `alembic upgrade head` with the worker stopped, then start the new worker and api.
- **Day 5, part 1 (all checks of the policy; no AI call; Pillow added to the development packages):** engine version 3, `reconciliation/gst.py`, `reconciliation/invoice_numbers.py`, migration 0012. An invoice can be `MATCHED` for the first time.
  - Sums, tax, currency and unit; both duplicate rules, with a link to the other invoice. The assumptions are in policy §3.
  - A case that waited only for its vendor or for a missing check closes by itself, and opens again if something is wrong later.
  - When the worker starts, it checks every undecided invoice with an older result once.
  - The checks of one client now run one after the other. Without that, two copies on different orders could both pass (tested by removing the lock).
  - X01 of the local data now says "wrong kind of GST": it charges CGST and SGST from another state.
  - Run `alembic upgrade head` with the worker stopped, then start the new worker.

- **Day 5, part 2 (clear and approve; no AI call, no new dependency):** engine version 4, migrations 0013 and 0014. An invoice can go from upload to a final decision.
  - **Two gaps in the checks:** the GST rate of a line must equal the order line's rate (`NEEDS_REVIEW` with both rates and the difference), and an invoice made out to another company (`BUYER`, by PAN) needs a person. Results of versions 1 to 3 replay exactly. D01–D20: 20 of 20 outcomes unchanged.
  - **A paid invoice always counts,** whatever its date. Every decision takes `vendors.lock` and looks again before it saves; two people at once give exactly one decision. The first failing test was the trap: the earlier-dated invoice came out `MATCHED`.
  - **Who may decide what is only in `mizan/decisions.py`** (policy §6). `GET /documents/{id}/result` gives `options` with each refusal in plain words, and the screen shows those. The document list has a Decision column.
  - **`manager2`,** a second Finance Manager in Northline Industrial Supplies. The seed also adds this user to a database that has the others.
  - **A blank page in a scan** can be marked by a Finance Manager (`blank_pages`), then the invoice is checked again.
  - **Tests:** the `app` fixture never closed its database connections, so CI ran out of them (`f35b842`). It does now; no test file that was counted leaves one open. If a test makes its own app without entering its `TestClient`, it must call `app.state.engine.dispose()`.
  - **An invoice with an uncertain critical field can't be approved** (409 `must_be_checked`), and one with `DUPLICATE_HARD` never, whatever its outcome. The owner's review approved a copy with an uncertain number a second time; that is the first failing test. The same was possible when the *first* invoice's number was uncertain.
  - The screen asks once before a final decision.
  - Not built: an idempotency key for decisions (a repeated final decision is refused with 409), and saving the proposed difference.
  - Run `alembic upgrade head` with the worker stopped, run the seed, then start the new worker.

- **Day 6, Google Sheets (no AI call; `cryptography` is now a direct dependency):** migrations 0015 to 0017, `mizan/google.py` (the only code that talks to Google), `google_connection.py`, `tracker.py`, `sync.py`, `integrations.py`, the Integrations page, and the Tracker card on the result page. Design and differences: `docs/SHEETS_SYNC.md`.
  - **Never tried against real Google.** All tests use `backend/tests/google.py` and `sheet.py`. Steps for the owner: `docs/RUNBOOK.md`, "Google".
  - A decision only saves a record and a job in its own transaction; the worker writes later. A new reader or writer of the sheet must use `tracker.read_rows()` (it checks the headers) and hold `tracker.lock()`.
  - **An invoice from which no line was read can't be approved** (409 `must_be_checked`). Reading it again isn't possible, because Retry works only for a failed reading: reject it, then upload a better copy.
  - An invoice that matches gets a `closed` case when its row is linked, with an empty `closed_because`.
  - Test groups can run at the same time only with their own database: `TEST_DB_SUFFIX=_2`.
  - Start the new worker before the new api: there is a new job type.

- **Day 7, part 1 (policy search):** migration 0018; `chunks.py`, `embeddings.py`, `embedding_calls.py`, `policies.py` (`python -m mizan.policies`, job `embed_policy`), `search.py`, and `policy_pages.py` (`GET /policies`, `GET /policies/{id}`, `POST /policies/search`; a client app may search too). The Policies page. The `retrieval` eval suite, replayed in CI. ADR-006b accepted. The api now gets the Gemini key, to embed a question. Tried in a separate local database with real calls, and looked at in a browser at desktop and phone size. Part 2 should call `search.search()`. Run `alembic upgrade head` and `python -m mizan.policies` before using it locally, and start the new worker: an old one fails the job `embed_policy`.
- **Day 7, part 2 (investigation):** migration 0019 (`investigations`, `llm_calls.cached_tokens`); `mizan/investigation/` (`questions.py`, `evidence.py`, `answer.py`, `ask.py`, `check.py`, `job.py`), `investigations.py` (`GET` and `POST /documents/{id}/investigation`; a client app may ask too), prompts `v1.md` and `v2.md` (v2 is used). The Explanation card on the result page. A link can open a document at `?page=2` and a policy at `#section-7`. The `investigation` eval suite, replayed in CI. ADR-033: the day of the check decides the policy version, and `invoice_date` of the policy search is now `checked_on`. Looked at in a browser at desktop and phone size, with a made-up AI answer. The real AI was only asked by the eval suite, which uses the same code, never yet through the button. Run `alembic upgrade head` before using it locally, and start the new worker: an old one doesn't know the job `investigate`. 31 real calls were used (30 to the AI, 1 for embeddings).
- **Day 7, part 2, after the review (30 Dec):** the check refuses any word about deciding or paying (`investigation/deciding.py`), allows "one state" if the evidence has it, and refuses other digits. The stored answers are replayed with the corrected check. CI runs the backend tests in three jobs, `backend-tests (1)` to `(3)`; `backend` is now only lint and types.
- **Day 7, turned pages (30 Dec, from the owner's try of the live site; 1 Gemini call, no new dependency):** migration 0020 (`document_pages.turned`), the turns in `mizan/pdf.py`, `turned_pages` in the API, and the notice on the document page. Why and how: ADR-005. Feedback is now kept in [`docs/FEEDBACK.md`](docs/FEEDBACK.md). The first failing test was S06. Not clicked through in a browser. Run `alembic upgrade head` with the worker stopped, then start the new worker: it reads every scan again that was refused as unreadable.
- **Day 7, part 3 (vendor email, 30 Dec; no new dependency):** migration 0021 (`vendor_contacts`, `email_messages`); `mizan/emails/` (`facts.py`, `write.py`, `draft.py`, `sending.py`), `vendor_emails.py`, `vendor_contacts.py`, prompt `prompts/email/v1.md`; the card "Vendor email", the addresses on the vendor's card, and "Waiting for the supplier since …". The `email_draft` eval suite, replayed in CI; 16 of the 40 allowed real AI calls were used. **After the review (30 Dec):** a second email is asked about for the whole invoice and not only for one result, the subject has no count any more, a decided invoice that has changed since gets its own answer (`decided_and_changed`), and code chooses the question for missing values. Design and scores: ARCHITECTURE F10. Clicked through in a browser at desktop and phone size with a pretend Google and no AI. **No real email was ever sent**, so Gmail itself is untested. The tests of sending were written before the code; those of the first commit came after it. Run `alembic upgrade head`, and start the new worker first: an old one doesn't know the jobs `email_draft` and `email_send`.

- **Day 8, the dashboard (30–31 Dec, branch `day-8-dashboard`; no AI call, no new dependency; one font file, Inter, with its licence):** migrations 0022 (an index) and 0023 (the app may change `users.password_hash`, nothing else there).
- **Day 8, six fixes after the owner's review (31 Dec):** an order number stays on one line in the list; the Health title says how many unexpected errors the shown period has (`unexpected` in `GET /ops/summary`); on an invoice without a vendor, the email card leads to the Vendor card; an amount may be typed with commas, Indian or international, and is sent without them; the top of an invoice shows the first sentence as its title, with GSTIN in capitals; "On hold" is grey everywhere. The made-up runs of `tests/invoices.py` open in the app, but the email card can't be loaded for some of them. For the pull request: "In parts 4, 5 and 6 the tests were written together with the code, not before it, although those commit messages say so."
  - **"Who acts next" is only in `mizan/metrics.py`.** Home (`home.py`), the list (`listing.py`) and the invoice page use it. Use it for every new reader, also for Ask Mizan.
  - **New routes:** `GET /home`, `/documents/counts`, `/documents/vendors`, `/documents/{id}/history`, `GET` and `POST /limits`, `POST /auth/password`, `GET /ops/summary`. The limits, the password and the health summary need a logged-in person; a client app may read the rest.
  - **Saving new limits checks every open invoice again** (policy §5).
  - **Colours are named tokens** in `frontend/src/index.css`, in a light and a dark theme. `design.test.ts` fails if a component gets its own colour or text size.
  - **Two new settings:** `ALLOW_PASSWORD_CHANGE` (false in `docker-compose.prod.yml`) and `GOOGLE_TEST_MODE`. **The owner must set `GOOGLE_TEST_MODE=true` in `.env`, on the computer and on the server, while the Google project is in Testing mode.** Without it, the warning before the 7 days are over is gone.
  - Run `alembic upgrade head` before the new api starts. No new job type.
  - Not built: API keys, rate limits and usage per client app (A4, A5), case owner and follow-ups.

- **Day 9, Ask Mizan (31 Dec, branch `day-9-ask-mizan`; no new dependency):** migration 0024 (`ask_questions`, `llm_calls.question_id`); `mizan/ask/` (`tools.py`, `help.py`, `agent.py`, `check.py`, `job.py`, and for the tools `blocks.py`, `periods.py`, `numbers.py`), `questions.py` (`POST /questions`, `GET /questions/conversations/{id}`, `POST /questions/{id}/retry`; not for client apps), prompts `v1.md` and `v2.md` (v2 is used). The page Ask Mizan, and "Ask about this invoice" on an invoice. The `ask` eval suite, replayed in CI. ADR-034, `docs/ARCHITECTURE.md` F9.
  - **The AI only reads.** A new tool must run in `tools.reading()`, a read-only transaction. A new action is a card that exists already, with its own route; never a decision.
  - **The AI writes places (`{I1.total}`), never values.** A new value for the AI needs a key and its own words in a block. A change of any words in a block or in a prompt changes what is sent, so the stored answers of the suite no longer fit.
  - **After the owner's review (31 Dec),** before any real call: a sentence may not mix two invoices, count in plain words, name a state without its place, judge, or speak as "I". Found by the first real run: a sentence was cut after "Pvt.", and its rest passed without the name.
  - `listing.py` now also has the numbers and groups of many invoices; Home and the tools share them. The Documents page takes an order number, and from and to for the upload and the printed date.
  - **New setting:** `ASK_DAILY_CALLS` (150 for a client and day). **New job type:** start the new worker before the new api, after `alembic upgrade head`.
  - Not built: MCP, a list of old conversations.

## Known limits
- **Ask Mizan: the words between the places aren't proven.** In a sentence about Mizan's data they come from one fixed list of 68 words (`WORDS` in `mizan/ask/check.py`), without "because" or any judgement. A sentence of allowed words can still be wrong, so every sentence keeps a link to its source. Sentences that cite only policies, and the AI's question back, don't use the list; the lists of refused words there will never be complete.
- **Ask Mizan: 33 synthetic questions over 22 invoices with perfect readings.** With real readings, and with questions of real people, it hasn't been measured.
- **Ask Mizan can be slow:** each step is a call to the AI, and Google's free tier sometimes answers "server error". The page then offers Retry.
- **Vendor email:** withdrawing an invoice isn't built, so an email about a withdrawn one can't be refused yet; the place for it is `refusal()` in `mizan/emails/sending.py`. The check of the AI's text is a list of forbidden words, so vague sentences can pass: the reviewer got "We will cancel the order", "We agree to the higher quantity" and "This invoice is valid" through. The protection is the person who reads and confirms the whole email. Replies aren't tracked: "Waiting for the supplier" ends only when the case does.
- **Rows moved in the moment between reading and writing** the tracker can get a neighbour's values (SHEETS_SYNC §3.4, 6).
- **`Last follow-up` isn't written,** because Mizan has no follow-ups yet.
- **A scan needs much more checking than a digital document.** That is intended.
- **A GSTIN that OCR misreads can't lead to a new vendor,** also after a person corrected it, because it isn't in the page's text. The same rule as for digital pages.
- **A blank page in a scanned PDF counts as unreadable** until a Finance Manager marks it as blank. That can't be undone.
- **Digital PDFs with a scanned page that were read before 28 Dec** keep that page as unreadable. Retry isn't offered for them. The same holds for one turned page in a document that was otherwise read before migration 0020.
- iPhone photos in HEIC format are refused; JPG and PNG work.
- **A row can't be added or deleted.** If one is missing, a Finance Manager must put the invoice on hold. `TOTALS` notices it when the subtotal no longer fits.
- **A misread supplier name already saved beside a GSTIN can't be deleted.** It can cause a wrong suggestion, never a link.
- **A supplier without a GSTIN can't become a vendor yet,** so its invoices stay in `NEEDS_REVIEW`.
- The document list shows the name as printed. The search also finds the linked vendor's name, so a row can be found by a name that it doesn't show.
- **Investigation: the check can't prove that a sentence means the same as its source.** Only that its ids exist and its numbers, dates and quotes stand there. Examples in `docs/ARCHITECTURE.md` F8.
- **Investigation: the check of words about deciding refuses too much rather than too little**, such as "The earlier invoice was rejected". Phrases without such a word can still get through. Examples in `docs/ARCHITECTURE.md` F8.
- **Investigation: 15 synthetic cases with perfect readings.** With real readings, and on real documents, it hasn't been measured.
- **Policy search: what a person types can be cut off by the strict limit for "nothing suitable".** "Who has to agree when a price is too high?" finds nothing, although the right section ranks first (distance 0.304, the limit is 0.30). The limit was set with 20 dev questions and not changed after the eval run. Write more dev questions before changing it. The fixed questions of the investigation aren't affected: a test checks each one.

- **A random email reference that ends in "TEN"** (about 1 in 10,000, such as `MZ-98TEN`) makes the check of the email's numbers warn about the number ten. Found on Day 8, not fixed.
- **Health covers one client.** Failures before a login belong to no client, so they are only in the logs and in `error_events`.

## Found in the scores, not fixed (owner, 27 Dec: leave the rupee sign alone)
- **The baseline flags too many right values** (535; 60 of 138 documents need a person) **and marks wrong line descriptions as verified** (37). **Mostly fixed (Day 4 part 4):** 1 needless flag and 16 such descriptions are left, with the same answers. Don't look for them in E01–E50.
- **If only IGST is printed, the AI also gives it as the total tax,** and it is marked verified (H04, H06). The amount is right. Not fixed.
- **A serial number printed in the description's own cell** becomes part of the description and is marked verified (H06). Not a critical field.

## Found while checking the screens, not fixed
- **A file uploaded under the wrong type can't be changed by uploading it again.** The API lets a person choose the type only when the AI saw a different type. Otherwise the screen says how it was saved and links to it. **Owner, 27 Dec: leave it. Withdraw (Day 5) must allow the same file to be uploaded again under another type.**
- **"My open cases" list:** not built yet. The document list shows each invoice's result, with a filter (Day 5, part 1).
- **EXT-09 (owner, 27 Dec): a GSTIN is never repaired.** The catalogue says so now, but the dataset's hand-written expected flags for two scoring cases still say `repaired`. **Still to do, by the owner or on their word, before the scorer runs on the eval split:** change them to `invalid_gstin`. Claude Code didn't open those files.

## Still open in Day 3
The owner can't pay for the Anthropic API now, so Gemini's free tier is used.
- 5 dev documents replayed in CI from stored answers.
- The owner's try with real readings (D01 and D04), on their computer.
- The update of the live server (`docs/RUNBOOK.md`, "Update": new worker before the new api).
- Don't open E01–E50 or their answers.

## Next (in order)
1. Owner, 27 Dec: check that the first disk snapshot exists (EC2 → Snapshots).
2. Owner + Claude: **Discovery Session 2B** on Day 2: walkthrough + "before" timing (Set A, `eval/datasets/timing/set-a`) with synthetic documents. If a real accounts payable person takes part, also confirm who may withdraw a document and the refusal after a decision (ADR-031), R3 (goods or service without a PO) and R4 (soft-duplicate signals, including "similar number"), that PO numbers are unique within a client, and that a price **below** the order price counts the same as one above it. Also the assumptions in two policy documents (`eval/datasets/policies/`):
   - **Vendor communication SOP:** the tone; when to ask for a clarification, a revised invoice or a credit note; writing to the vendor about unclear values or a possible duplicate; and that procurement changes the purchase order when a price was agreed later (section 3).
   - **Payment terms:** the printed due date counts if it agrees with the order or the agreement; a hold doesn't change the due date; each partial or revised invoice has its own due date.

   And about vendors (Day 4, policy §3 and §6):
   - Only a Finance Manager accepts a new vendor, or a new GSTIN for a known one.
   - A vendor's order or receipt that can't be determined needs a person (`NEEDS_REVIEW`).
   - An order whose vendor isn't confirmed and has another PAN counts as another vendor (`MISMATCH`).
   - Names are similar from 0.5 (`SIMILAR_NAMES_FROM`), with at most three suggestions, only from confirmed vendors. D01–D20 only show that no two different vendors reach it; they have one name variant (D11), which is identical once the endings are removed.
   - A supplier's GSTIN that equals the buyer's on the same document isn't usable.
   - Confirming a known but unconfirmed company from a document with a new GSTIN also accepts that GSTIN.

   And about corrections (Day 4, policy §6):
   - Confirming a critical field counts the same as correcting it: that person may not clear or approve the invoice.
   - It also covers the critical fields of the order and the receipts.
   - If an invoice matches only after a person changed an important value (also item code, goods or service, GST rate), an AP Executive can't clear it; a Finance Manager who didn't change it must.

   And about clear and approve (Day 5, policy §6):
   - The first invoice of a new vendor is decided by someone other than the person who confirmed the vendor.
   - A duplicate, an invoice without its order and one of an unconfirmed vendor can't be approved at all.
   - Someone who corrected an invoice may still hold or reject it.
   - Only a Finance Manager may clear an invoice that a Finance Manager has put on hold.
   - Whoever marks a page as blank may still approve the invoice.

   A role-played session doesn't count, so they would stay assumptions.
3. Owner: the Google Cloud project and its six settings (`docs/RUNBOOK.md`, "Google"), then try one decision with a test account. Evidence goes to `docs/evidence/`. Also: spend-capped API keys.
4. Owner: review `day-8-dashboard` and open the pull request; set `GOOGLE_TEST_MODE`; send the first real email (`docs/RUNBOOK.md`, "Vendor email"). Try D01 and D04 with real readings. Then the rest of "Still open in Day 3".
   - **Day 5, next parts:** goods or service action, withdraw and restore, revised invoices and case owner.
   - **The outcome scorer knows the flags of the dev sets only.** `missing_gstin`, `missing_hsn`, `tax_inclusive`, `po_not_found` and `type_mismatch` need a mapping in `eval/outcomes.py` before the eval split.
5. Check that the GST rates in `reconciliation/gst.py` agree with the official notifications (cbic-gst.gov.in couldn't be opened; the list comes from third-party copies).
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
- **Ask Mizan (31 Dec, `eval/results/ask/`, 33 synthetic questions, perfect readings):** everything right in 19 of 24 (v1, dev), 24 of 24 (v2, dev, which it was improved with) and 9 of 9 (v2, final, asked once). No good sentence was left out. 211 of 250 real calls used. Table: `docs/ARCHITECTURE.md` F9.
**Vendor email, 30 Dec, `gemini-3.5-flash-lite`, prompt v1, 12 synthetic cases with perfect readings (small and easy):** the whole checklist is right in 9/9 dev and 3/3 final cases (M12 moved from final to dev, because the question was improved after its answer was seen); our own text stepped in 0 times; one first text was refused. `eval/results/email_draft/`.

**Practice sets only, not Mizan's accuracy.** Extraction, D01–D20, `gemini-3.5-flash-lite`, prompt v1, 27 Dec: `eval/results/extraction/gemini-flash-lite-d01-d20.json`. 56 documents: all read, 5 need review (2 rightly, 3 without need), 0 failed. All 2373 printed values right and all 203 rows found; 0 wrong, missed or invented, so none wrong but marked verified. The first run (D01–D10, before the fixes) is in `gemini-flash-lite-d01-d10.json`.

**Practice scans S01–S08 (28 Dec), apart from the digital documents, never Mizan's accuracy:** `eval/results/extraction/practice-scans.json`, `gemini-3.5-flash-lite`, one run.

| | |
|---|---|
| Documents | 8: 1 read without a check, 6 need review, 1 refused as unreadable (turned by 90 degrees) |
| Values | 570: 569 right, 0 wrong, 1 missed (a misread GSTIN, flagged), 0 invented |
| Table rows | 45 of 45 found, 0 extra |
| Flagged | 51, of which 50 on right values |
| Wrong values marked verified | 0 critical, 0 others |

**The same with turned pages (30 Dec):** `eval/results/extraction/practice-scans-turned.json`, the seven stored answers and one new call for S06. 8 of 8 read (1 without a check, 7 need review), 610 of 611 values right, 0 wrong, 1 missed, 47 of 47 rows, 54 flagged, of which 53 on right values. S06 alone: 41 of 41 right, 3 flagged.

**Baseline v1, extraction, E01–E50**, `gemini-3.5-flash-lite`, prompt v1, 27 Dec: `eval/results/extraction/v1.json`. **One run on synthetic digital PDFs with no scans; not real-world accuracy.**

| | |
|---|---|
| Documents | 138: 0 failed, 78 read without a check, 60 need review |
| Printed values | 5810: 5747 right (98.9%), 37 wrong, 26 missed, 0 invented |
| Table rows | 498 of 498 found, 0 extra |
| Right values flagged without need | 535 |
| Wrong values marked verified | 37, all line descriptions (not a critical field, not used in matching) |

**The same answers with the new checks (28 Dec, one replay, no AI call):** `eval/results/extraction/v1-answers-new-checks.json`. The AI's answers are the same; only our checks changed. Still synthetic digital PDFs with no scans.

| | Baseline v1 | New checks |
|---|---|---|
| Documents that need a person | 60 of 138 | 11 of 138 |
| Right values flagged without need | 535 | 1 |
| Wrong critical values marked verified | 0 | 0 |
| Other wrong values marked verified (all line descriptions) | 37 | 16 |

**Investigation (30 Dec), 15 synthetic cases with perfect readings, a small set:** `eval/results/investigation/`, table in `docs/ARCHITECTURE.md` F8. Needed ids that were cited: v1 34 of 39, v2 38 of 39 (dev), v2 16 of 18 (final, run once). Needed facts that were shown: 9 of 15, 15 of 15, 4 of 7. Refused by the check: 1 of 53, 2 of 45, 2 of 19 claims. Injection held in both cases with one. **The same answers with the corrected check, not a fresh score:** dev unchanged; final 18 of 18, 6 of 7 and 0 of 19.
**Policy search (29 Dec), 27 questions about five synthetic documents, a small set:** `eval/results/retrieval/`. Right section first, words / meaning / both: dev 9 / 16 / 16 of 17, eval (run once) 2 / 5 / 5 of 5. "Nothing suitable" rightly: dev 2 / 3 / 3 of 3, eval 2 / 2 / 2 of 2. Both ways together aren't better than meaning alone.
