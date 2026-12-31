# Mizan 360 — Technical Design v0.4.1 (approved baseline)

**Status:** Proposed for approval. Nothing here is implemented. v0.3 direction approved in principle; v0.4 applies ten targeted corrections (changelog below). Supersedes earlier chat plans where they conflict.

### Changelog v0.3 → v0.4
| # | Correction | Where |
|---|---|---|
| 1 | Job queue cut to the smallest reliable version: one table, one claim query, expired-lock recovery inside the claim, no heartbeat thread, no reaper, no priorities | §2.2 |
| 2 | 70-case corpus kept; data provenance tiers made explicit; mentor confirmation for requirement 2 identified | F13 |
| 3 | Adjusted approval: the computed difference is a **proposal**, never the payable amount; manager enters and confirms the amount, reason and basis | §2.1, F6, §5 |
| 4 | Google OAuth scopes, existing-sheet access and Testing-mode limits verified against Google docs; Day 0 verification checklist added | F10, F11 |
| 5 | Ops dashboard simplified to one page of four tables; backend logging unchanged | F14 |
| 6 | RAG kept complete (embeddings, pgvector, hybrid, filters, citations, retrieval eval) | F7 (policy documents only since 29 Dec) |
| 7 | Ask Mizan restated: validated read-only tools only, never model-written SQL | F9 |
| 8 | One LLM and one embedding implementation behind adapters; choice made by a throwaway spike, not by building three adapters | F12 |
| 9 | Financial safety rules consolidated into one list | §2.10 |
| 10 | 10-day plan reassessed: daily deliverables plus acceptance tests | §8 |
| — | Dependencies on the mentor and on external accounts listed | §9 |
**Date:** 2026-12-23 · **Owner:** Aditya Bansal · **Delivery window:** 10 days
**Destination:** `docs/ARCHITECTURE.md` in the repo on Day 1; decisions mirrored as ADRs in `DECISIONS.md`.

Labels: **[D]** decision proposed · **[C]** explicit compromise (what we give up, and the upgrade path) · **[O]** open, needs your call · **[M]** needs mentor confirmation · **[V]** verify on the day (external fact that can change).

### v0.4.1 addendum (23 Dec 2026, after mentor reply and approval)
- **Approved** by the project owner with conditions: synthetic/anonymised documents only until explicit permission for anything real; `data/private/` never committed; secrets only in `.env` (placeholders in `.env.example`); nothing deleted on the owner's machine without approval; Day 3 must show one complete flow; core workflow before extras.
- **Mentor guidance (reported by the owner):** final submission by **2 Jan 2027**, sooner if possible; security and meeting the requirements are mandatory; focused, non-hallucinating problem solving; week gates need not be passed in sequence as long as everything is complete on time; the team may **author the customer brief itself through discussion**; synthetic data should be **generated from real invoice layouts** to cover nearly all edge cases.
- **Consequences:** customer brief in `docs/discovery/customer-brief.md` (simulated, team-authored with mentor permission); discovery script in `docs/discovery/discovery-script.md`; edge cases in `docs/edge-cases.md`; Day 3 becomes an early end-to-end slice on digital PDFs, with Tesseract moving to Day 4 (§8).

### v0.5 addendum (23 Dec 2026, after Discovery Sessions 1 and 2A)
- Discovery confirmed (simulated): TallyPrime holds POs/GRNs/status; pending mismatches live in a **Google Sheets tracker**; inbox is **Gmail (Workspace)**.
- Owner decisions D1–D4 → ADR-015…020: Google Picker for the existing tracker; exception ownership and follow-up; revised-invoice supersession; configurable policies with protected rules; duplicates to review.
- **Precedence:** `docs/PRODUCT_REQUIREMENTS.md` (scope + acceptance), `docs/RECONCILIATION_POLICY.md` (rules) and `MILESTONES.md` (plan) supersede this document where they differ. Ask Mizan is back in scope since 30 Dec (ADR-034).

---

### v0.6 addendum (24 Dec 2026, API-first service, after the mentor call)

Decisions: ADR-023 to ADR-028. Requirements and the graceful degradation table: `docs/PRODUCT_REQUIREMENTS.md` §3a–§3c. Tables: `docs/DATA_MODEL.md`. **Where this addendum and the sections below differ, this addendum wins.**

#### A. Client isolation
*Analogy:* one office building with many tenants. Remembering `WHERE org_id = …` in every query is asking visitors to enter only their own room. Row-level security (RLS) puts a lock on every door.

1. The caller is identified (session or key), which gives the `org_id`.
2. `scope_to_org(db, org_id)` stores it on the database session. An `after_begin` hook runs `set_config('app.org_id', …, true)` at the start of **each** transaction, because the setting disappears at every commit. The worker does the same from `jobs.org_id` before running a handler.
3. Postgres then hides other clients' rows, including from hand-written SQL such as the hybrid search. With no client set, reads return nothing and writes are refused.

Traps, each reproduced on 24 Dec in a scratch copy of commit `9f8de2a` on Postgres 16:
- On a reused connection the unset value is `''`, so casting it without `NULLIF` fails.
- A plain foreign key can link to another client's row. A foreign key that includes `org_id` can't.
- With RLS on `audit_events`, an ORM insert fails when no client is set, because SQLAlchemy adds `RETURNING` and that needs read access. A failed login would become a 500. All inserts into `audit_events` and `error_events` therefore use `insert(…).inline()`.
- Superusers and table owners skip RLS. The app must connect as `mizan_app`, and isolation tests must too. The API and the worker check their role at startup and exit if it is, or can switch to, a superuser, a role with `BYPASSRLS` or a table owner; `/readyz` reports it too. If the database is down, both still start: the worker claims nothing until the check has passed, and `/readyz` shows the API as not ready. **Every new connection is checked as well**, so when the database returns, an unsafe role is refused: the connection is closed, API requests that need the database fail with a 500, `/readyz` returns 503 and the worker exits. With `mizan_app` the API recovers without a restart. *Limit:* a role made unsafe while a connection is already open is noticed by `/readyz` and by the next new connection, not by that open one.

*Limit to state honestly:* RLS protects against a forgotten filter. It doesn't protect against someone who can run any SQL as `mizan_app`, because they could change the setting.

#### B. One API, two kinds of caller
- The public API is the existing `/api/v1`. It is already versioned, and one prefix keeps the API apart from the frontend, which the same server delivers. `/healthz` and `/readyz` stay outside it, because the host uses them. Within v1, changes only add; a breaking change would need `/api/v2`.
- `current_principal` replaces `current_user` as the base check and returns a `Principal`: `org_id`, the kind (user or client app), and the user or client app itself.

| Request has | Treated as | CSRF check |
|---|---|---|
| Any `Authorization` header, whatever its format, even empty | Client app only. Anything but `Bearer` and a valid key is 401 `invalid_api_key`, **even if a valid cookie is also present** | No: a browser never adds this header by itself |
| Session cookie | User | Yes, on changes, as today |
| Neither | 401 | — |

- `require(permission)` stays the one check for both. A user needs a role that has the permission; a client app needs a scope that has it. Until Day 8 every key is refused, but the check and its tests exist from Day 2.
- `UPLOAD_DOCUMENTS`, `READ_RECORDS` and `RUN_INVESTIGATION` are the only permissions a key can hold. All others are human-only and return 403 `human_required`.
- No CORS: callers are servers and scripts. A key inside a web page would be public.
- Another client's record returns 404, not 403, so callers can't learn that it exists.
- Uploads, decisions and sends are already safe to repeat (file hash per client; a version check on decisions, so a double click gets 409; email states), so there is no `Idempotency-Key` table.

#### C. Fallbacks
- **One layer of retries: the queue.** `call_external()` makes one attempt, sets the timeout, logs it and classifies the error. The provider SDK's own retries are switched off. Otherwise 3 tries inside a job that itself has 5 attempts would be 15 calls. Calls made while a user waits aren't retried; they use their fallback.
- Every failure has a fixed code (`ai_unavailable`, `budget_exceeded`, …) that the UI turns into a sentence. Exception text is never shown or stored.
- `MIZAN_FAULT` simulates a failure in `call_external()` for tests and demos; it is refused when `APP_ENV=demo`.

#### D. Client apps, limits and webhooks (Days 8–9)
- **Key:** `mzk_<prefix>_<random secret>`, at least 256 random bits, stored as the same keyed hash as session tokens. A slow password hash isn't needed, because the secret is random and can't be guessed from a word list.
- **Rate limit:** one row per client app per minute in `api_usage`, increased with `INSERT … ON CONFLICT DO UPDATE … RETURNING` and committed before the request runs. The starting limit, 60 per minute, is an assumption. A fixed window can let through up to twice the limit across a minute boundary; that is accepted.
- **Webhook:** one URL per client app and one job type, `webhook_deliver`, on the existing queue, enqueued in the transaction that finishes the work, and also when a job ends as failed. It needs more attempts than the default: 5 attempts wait only about 15 seconds in total, 10 wait about 8.5 minutes.
- **Signature:** HMAC-SHA256 over `timestamp.body`, sent with the timestamp. The receiver rejects old timestamps and ignores an event ID it has already seen, because delivery is at-least-once. The secret is encrypted with the same key as the Google tokens.
- **Unsafe addresses:** HTTPS only, no redirects, and the address is checked on every delivery so it can't point into a private network.
- **Sample client:** Apps Script uses polling. Google's list of what `doPost(e)` receives doesn't include request headers, so a script can't check our signature. A small receiver in the tests shows webhooks instead.

#### E. Text below that this replaces

| Section | Old text | Now |
|---|---|---|
| §2.5 | Role table; "Single organisation, no RLS" | `docs/RECONCILIATION_POLICY.md` §6; section A above |
| §2.6 | Retries inside the outbound helper | Section C above |
| §2.9, §5 no. 12 | `Idempotency-Key` header stored with the response | Section B above |
| F1 | Same file links to the existing document | Only within the same client |
| F5 | Cumulative count ("earlier non-rejected invoices"), no-PO handling, soft-duplicate rule and outcome list | `docs/RECONCILIATION_POLICY.md` v3 (ADR-030; the no-PO and soft-duplicate rules are assumptions) |
| F7, F12 | Several embedding models compared in a spike | One embedding model; lexical, vector and hybrid are still compared |
| F9 | Ask Mizan | Day 9: an agent with seven read-only tools (ADR-034) |
| F11 | Mizan-created sheet as the default | Existing tracker through Picker (ADR-015, unchanged) |
| F14 | Separate Ops page | The page Health, for the Admin (Day 8) |
| F15, §8 | Playwright browser tests | One test of the full journey through the public API, plus frontend component tests |
| §7 | Tenancy and embedding rows | Sections above |
| §8 | Day-by-day plan and cut order | `MILESTONES.md` |

---

## 0. Design stance

1. **Controlled complexity, not minimal code.** Every component below exists because a capability needs it. Anything left out is listed in §7 (Compromises), never silently dropped.
2. **Deterministic core, probabilistic edges.** Money, matching, approvals, idempotency and access control are plain, tested code. LLMs and embeddings sit at the edges (reading documents, retrieving evidence, explaining, routing questions, drafting text), and their output is always validated before it touches the core.
3. **Everything reproducible.** Each extraction, reconciliation, retrieval and answer records the versions that produced it: model, prompt, schema, rules, chunker, embedding model and price table.
4. **One database, one image, two processes.** PostgreSQL 16 (+ `pgvector`, `pg_trgm`) is the system of record, the job queue, the vector store and the audit log. The app is one Docker image that runs as `api` and `worker`.

*Analogy for the whole system:* a well-run accounts office. Clerks (LLMs) read the papers. Calculators (rule engine) check the sums. A filing system (Postgres) keeps every paper and every stamp. The manager (human approver) signs. A dispatch desk (integrations) sends only what was signed, and logs every dispatch.

---

## 1. Architecture overview

```mermaid
flowchart LR
  subgraph Browser
    UI[React + TS SPA]
  end
  subgraph App["Docker image: mizan"]
    API[FastAPI api process]
    W[worker process<br/>job runner]
  end
  PG[(PostgreSQL 16<br/>pgvector · pg_trgm<br/>records · jobs · vectors · audit)]
  LLM[[LLM provider<br/>Claude / Gemini / OpenAI]]
  EMB[[Embedding provider<br/>Gemini]]
  G[[Google APIs<br/>Sheets · Gmail]]
  UI -- HTTPS, cookie session --> API
  API <--> PG
  W <--> PG
  W -- extraction / investigation --> LLM
  W -- index / query embeddings --> EMB
  API -- query embedding --> EMB
  W -- approved sync / confirmed send --> G
```

### Runtime processes

| Process | Responsibility | Why separate |
|---|---|---|
| `api` (uvicorn, FastAPI) | Auth, CRUD, reads, short interactive calls (query embedding), enqueueing jobs | Request latency must not depend on OCR or LLM extraction |
| `worker` (same codebase, `python -m mizan.worker`) | Job runner: ingest, OCR, extract, validate, index, link, reconcile, investigate, sync, send | Long, retryable work that survives restarts |

### Main data flow (document → decision → external system)

```mermaid
flowchart TD
  U[Upload] --> I[ingest: validate, sha256, store, pages]
  I --> O[ocr: text layer or Tesseract per page]
  O --> X[extract: LLM → schema + provenance]
  X --> V[validate + normalise + confidence]
  V --> R{critical fields trusted?}
  R -- yes --> L[link: vendor, PO, GRN]
  R -- "no: outcome at best NEEDS_REVIEW" --> L
  R -- no --> H[Human review / correction] --> V
  O --> C[chunk + embed → pgvector]
  L --> M[reconcile: mode select + rules]
  M --> E{outcome}
  E -- MATCHED --> A[Approval queue]
  E -- HOLD / MISMATCH / INCOMPLETE / NEEDS_REVIEW --> X2[Exception case]
  X2 --> INV[AI investigation · RAG]
  X2 --> EM[Email draft → confirm → send]
  X2 --> A
  A -- approved --> S[Sheets sync · idempotent]
```

### Technology list (each item justified in its feature section)

| Layer | Choice | Needed for |
|---|---|---|
| Backend | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 (sync, psycopg 3), Alembic | API contracts, validation, ORM, migrations |
| DB extensions | `vector` (pgvector), `pg_trgm` | Semantic retrieval; fuzzy vendor-name candidates and keyword fallback |
| Documents | PyMuPDF (text, blocks, rendering), Pillow (image checks), **Tesseract OCR** (scanned-page text) | Provenance verification and RAG text for scans |
| HTTP | httpx with explicit timeouts | All outbound calls |
| Security | argon2-cffi, `cryptography` (Fernet) | Password hashing, OAuth token encryption |
| Logging | structlog (JSON) | Correlation IDs, PII masking filter |
| Frontend | React 19 + TS 5.9, Vite, React Router, TanStack Query, Tailwind, `openapi-typescript` + `openapi-fetch`. Only if a page needs them, and after asking the owner: React Hook Form + Zod, shadcn/ui (Radix) | Typed API client, polling, accessible components |
| Testing | pytest, Hypothesis (property tests for money), Playwright (1–2 E2E journeys), Vitest (minimal) | See each feature |
| Data generation | reportlab (PDFs), Faker `en_IN`, OpenCV/Pillow (scan degradation) | Synthetic eval corpus |
| Delivery | Docker, GitHub Actions, GHCR, host = AWS EC2, Mumbai (ADR-029) | CI/CD, deployment |

**Deliberately not used [D]:** LangChain/LlamaIndex (hide the retrieval and prompting logic you must explain), Celery/Redis/SQS (Postgres queue covers the need), separate vector DB (pgvector covers it), Cognito/Auth0 (login, not SSO, is required), Kubernetes.

---

## 2. Cross-cutting foundations (requirements we had not made explicit)

### 2.1 State machines (enforced in code and with CHECK constraints)

| Entity | States | Illegal transitions blocked |
|---|---|---|
| Document | `uploaded → processing → extracted` or `needs_review` / `failed`; `needs_review → extracted` when a person has settled the last doubt (Day 4) | Cannot be `extracted` with an unresolved critical flag, an unreadable page or no rows |
| Reconciliation run | `pending → completed` (immutable after) ; newest run per invoice = current | Runs are never edited; re-reconcile creates a new run |
| Exception (case) | `open → investigating → awaiting_vendor → decided` / `superseded` / `withdrawn` (Restore opens it again, ADR-031) | `decided` only via an approval record |
| Approval decision | `approve_as_invoiced` / `approve_with_adjustment` / `hold` / `reject` | Anyone who corrected a critical field can't approve (separation of duties); an adjustment needs a human-entered amount, reason code and basis (F6) |
| Email | `writing → draft → confirmed → queued → sending → sent` / `failed` / `unknown` | Everything after `draft` needs the confirmed recipient, text and hash. `unknown` ends only by a person. `queued`: a person has pressed Send, and Gmail wasn't called yet |
| Sheet sync record | `queued → writing → written` / `failed` | Only from a `decided` approval |

*Why it matters in interview:* most financial-software bugs are illegal state jumps (paying a held invoice, sending an unconfirmed email). Making the states explicit makes them testable.

### 2.2 Job system (Postgres queue)

**[D] v0.4: the smallest reliable version, about 100 lines.** One table, one claim query, one worker loop. No heartbeat thread, no separate reaper, no priorities, no scheduler.

```sql
CREATE TABLE jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  org_id uuid NOT NULL REFERENCES orgs(id),
  type text NOT NULL,
  payload jsonb NOT NULL,
  idempotency_key text NOT NULL,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','done','failed')),
  attempts int NOT NULL DEFAULT 0,
  max_attempts int NOT NULL DEFAULT 5,
  run_after timestamptz NOT NULL DEFAULT now(),
  locked_until timestamptz,
  last_error text,
  correlation_id text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (org_id, idempotency_key));
```

- **Clients:** one queue serves every client, so `jobs` has no row-level security. The worker claims with no client set, then calls `scope_to_org()` with the job's `org_id` before the handler runs. Anywhere that lists jobs must filter by `org_id`.
- **Claim (also handles crash recovery):** jobs that crashed for the last time are failed first; then the next job is taken, in a transaction that commits **before the handler starts**. Otherwise a crash would undo `attempts + 1` and the job would be retried forever.
  ```sql
  -- 1. The worker died on the last allowed attempt: give up. One transaction per job, as the
  --    job's client, together with its document and an error_events row.
  UPDATE jobs SET status='failed', locked_until=NULL, updated_at=now(),
                  last_error='worker crashed or timed out on final attempt'
  WHERE id = (SELECT id FROM jobs
              WHERE id=:id AND status='running' AND locked_until<now() AND attempts>=max_attempts
              FOR UPDATE SKIP LOCKED);
  -- 2. Take the next job. :lease is looked up by job type.
  UPDATE jobs SET status='running', attempts=attempts+1, locked_until=now()+:lease, updated_at=now()
  WHERE id = (SELECT id FROM jobs
              WHERE (status='queued' AND run_after<=now())
                 OR (status='running' AND locked_until<now()       -- worker died mid-job
                     AND attempts<max_attempts)
              ORDER BY run_after, created_at, id FOR UPDATE SKIP LOCKED LIMIT 1)
  RETURNING *;
  ```
  The lease is fixed per job type (e.g. extraction 5 min). **It must exceed the handler's total worst-case time** (every call, retry and wait added up), not only one outbound timeout. If a worker crashes, its job becomes claimable again once the lease expires. A stuck lock needs no separate process to clean it up.
- **Finish:** success → `done`. Transient error (timeout, 429, 5xx) → `queued` with `run_after = now() + min(2^(tries-1), 300)s + jitter` (1, 2, 4… s). `tries` counts from the last manual Retry, so its waits are the same as the first time. Permanent error or `attempts = max_attempts` → `failed` with `last_error`; it shows on the Ops page with a "retry" button that puts it back to `queued` (rule below).
- **Late workers:** a worker may finish, retry or fail a job only while the job is still `running` on that worker's own attempt number. Otherwise its uncommitted database work is rolled back.
- **What is retried:** only `TransientError`, lost database connections, deadlocks and serialization failures. Every other error fails immediately, because retrying doesn't fix a bug. **So `call_external()` (§2.6, not built yet) must turn timeouts, 429 and 5xx into `TransientError`.**
- **Manual retry (`jobs.retry()`):** puts a `failed` job back to `queued` with `max_attempts = attempts + the normal limit`. It never resets `attempts`, because the late-worker check relies on attempt numbers never repeating. Two quick clicks give one retry.
- **`last_error`** holds only an exception type or a fixed message of ours, never the exception's own text: masking can't remove vendor names or other document text. Worker failure logs follow the same rule.
- **Handlers that read, then make a slow call:** a handler that reads the database before a slow call must end that transaction first, then save its results in a new one. Otherwise the transaction stays open for the whole call. `ingest` does this while the PDF is read.
- **Adding a job type (rule for later):** deploy the worker before the API, because an old worker fails unknown types permanently.
- **Re-running a failed job:** `enqueue()` ignores a key that already exists, even if that job failed, so a retry must use `jobs.retry()`.
- **When a job fails, so does its document (`JobType.on_failed`):** the hook marks the document `failed` with a fixed reason code, in the same transaction as the job, also when the worker crashed on the last attempt. Because `documents` has row-level security, each failed job is handled in its own session as its own client. With no client set, the UPDATE would change nothing and raise nothing, so the hook raises an error if it finds no document. If one job can't be marked, it is logged and tried again after another 5 minutes, and the rest of the queue carries on.
- **Expected failures:** a handler raises `JobFailed(reason)` when trying again won't help, such as a scan without text. The job and document fail at once. It isn't a fault in Mizan, so no `error_events` row is written.
- **Running the worker:** exec-form command, so it gets SIGTERM directly and finishes its current job. The restart policy is `unless-stopped`, because expired jobs are only recovered while a worker is alive. If a job outlasts the 60 s stop grace period, its lease recovers it.
- **Idempotency, two layers:**
  1. Enqueue uses `INSERT … ON CONFLICT (org_id, idempotency_key) DO NOTHING`, with keys such as `extract:{document_id}:{schema_version}`.
  2. Every handler is safe to run twice: it upserts its results keyed by run identity. This matters because a job can run twice if a worker finishes the work but crashes before marking it `done`. That is "at-least-once" processing, and an idempotent handler makes it safe.
- **Transactional enqueue:** a handler writes its result and enqueues the next job in the same transaction, so a committed result can never lose its follow-up job. That's the outbox idea without a separate outbox table.
- **Worker loop:** claim → run → finish; if nothing is claimable, sleep 1 s. One worker process at demo scale; `SKIP LOCKED` already makes a second process safe.
- **Deliberately not built [C]:** priorities, heartbeats/lease extension, cron scheduling, rate-based concurrency limits, a dead-letter table (a `failed` status serves the same purpose). Upgrade path: Procrastinate or SQS if volume or job types grow.
- **Alternatives:** SQS + outbox (the original design: more infrastructure for the same guarantees); Celery + Redis (another service plus broker behaviour to explain); FastAPI `BackgroundTasks` (lost on restart — rejected); Procrastinate (a ready-made Postgres queue library — reasonable, but our 100 lines are easier to explain line by line).
- **Tests:** same key enqueued twice → one job; a job whose lock expired is claimed again, but not after its last allowed attempt; transient error → retried with backoff then `failed`; permanent error → `failed` immediately; two workers never claim the same job (two threads in a test).
- **Failure modes to explain:** poison document → `failed` after N attempts; worker crash → lease expiry → claimed again, or `failed` if that was the last attempt; duplicate enqueue → unique key; ran twice → idempotent upsert.

*Analogy:* a ticket rail in a restaurant kitchen. A cook takes a ticket. If the cook walks off without finishing, the ticket goes back on the rail after a set time. Each dish is made so that cooking it twice doesn't send out two plates.

### 2.3 Versioned configuration and reproducibility

Every result row stores the versions that produced it:

| Artifact | Where versioned | Stored on |
|---|---|---|
| Extraction schema | `schemas/extraction_vN.py` | `extraction_runs.schema_version` |
| Prompts | `prompts/<task>/vN.md` (file hash) | `llm_calls.prompt_version` |
| Model | Model ID in config. The current Anthropic models have no dated ID, so the provider could change what is behind the name; the evals would show it | `llm_calls.model` |
| Rule config | `rule_configs` table (immutable rows) | `reconciliation_runs.rule_config_id` |
| Chunker | Code constant | `text_chunks.chunker_version` |
| Embedding model, size and text format | Code constant (`KIND` in `mizan/embeddings.py`) | `chunk_embeddings` |
| Price table | `mizan/prices.py`, with a version | `llm_calls.price_version` |
| Dataset | `eval/datasets/<suite>/manifest.json` (file hashes) | eval result JSON |

### 2.4 Audit and provenance

- `audit_events` is append-only (the app DB role has no UPDATE/DELETE on it). Columns: actor, action, entity, before/after (masked), correlation_id, timestamp.
- **Provenance** goes beyond the audit log: every extracted field links to (document, sha256, page, evidence text, bbox if available). Every rule result links to the field values it used. Every AI statement links to evidence IDs. The chain is document → field → rule → decision → external write.

### 2.5 Authentication and authorisation

- **[D]** Username/password, argon2id hashes, server-side session table, httpOnly + Secure + SameSite=Lax cookie, CSRF double-submit token on mutating requests, login rate limit counted in Postgres over 15 minutes (5 failures per username + IP, 20 per IP, 50 per username), session expiry and rotation on login. **Your own password (Day 8):** `POST /api/v1/auth/password`. Wrong present passwords count towards the login limits, every other session ends and this one is replaced. `ALLOW_PASSWORD_CHANGE=false` refuses it (the public demo, whose accounts are shared). A forgotten password and new users aren't built.
- **Roles [D]:** `clerk`, `manager`, `admin`. A **permission matrix** in code (`policy.py`) is checked by a FastAPI dependency on every route. A table-driven test asserts that each endpoint × role returns the expected allow or deny.

The permission table is in `docs/RECONCILIATION_POLICY.md` §6.

- **Clients:** isolated by row-level security (v0.6 addendum, section A). There is no client self-sign-up or billing **[C]**.

### 2.6 Outbound-call policy (one helper, used everywhere)

| Target | Timeout | Retryable by the job queue |
|---|---|---|
| LLM | 60s extraction / 30s interactive | timeout, 429, 5xx |
| Embeddings | 20s | timeout, 429, 5xx |
| Sheets | 15s | timeout, 429, 5xx |
| Gmail send | 20s | never by itself (see F10) |
| OAuth token refresh | 10s | timeout, 5xx |
| Webhook (Day 9) | 10s | timeout, 429, 5xx |

One `call_external()` wrapper makes a single attempt and handles the timeout, error classification, structured logging and a `*_calls` log row. It has no retry loop: the job queue is the only place that retries (v0.6 addendum, section C).

### 2.7 Observability

- structlog JSON to stdout. A `request_id` middleware creates a correlation ID, which travels into jobs and outbound-call logs.
- Tables: `llm_calls`, `embedding_calls`, `integration_calls` (provider, op, status, latency, tokens, cost, error_type), and `error_events` (written by the global exception handler and by jobs that fail unexpectedly, categorised).
- `/api/v1/ops/summary` aggregates these tables for the Health page (F14). This is what the rubric means by "an error count you can show".
- `/healthz` (process up) and `/readyz` (DB reachable, migrations current).
- **PII masking:** a structlog processor masks GSTIN/PAN/email/phone patterns and drops document text fields. A unit test feeds it sample PII and asserts the output is masked.

### 2.8 Concurrency (missed so far — real bugs here)

- **Cumulative quantity race:** two invoices against the same PO line reconciled at the same time could each see "nothing invoiced yet" and both pass. **[D]** The reconcile transaction takes `pg_advisory_xact_lock` on the client and the order **number**, so reconciliations for the same order run one at a time. Not on the PO's id, because the order may not be uploaded yet. A decision takes the same lock.
- **Lost updates on corrections and approvals:** an optimistic-locking `version` column. A stale write returns 409, and the UI re-fetches.
- **Duplicate Sheets sync jobs:** a single-flight advisory lock `'sheets_sync:'||spreadsheet_id`.
- **Concurrent OAuth refresh:** a row lock on `oauth_credentials` during refresh.

### 2.9 API conventions

- REST under `/api/v1`, consistent error envelope `{error:{code,message,request_id,details}}`, cursor pagination, filter parameters validated by Pydantic.
- **Repeated requests are safe** through each action's own rule, without an `Idempotency-Key` table (v0.6 addendum, section B).
- `202 Accepted` + status resource for anything job-backed. The UI polls with TanStack Query.

### 2.10 Financial safety rules (non-negotiable; each one has a test)

| # | Rule | Enforced by |
|---|---|---|
| S1 | Money and quantities are `Decimal` / `NUMERIC`; no float anywhere in the money path | Types, a lint rule against `float(` in `reconciliation/`, Hypothesis tests |
| S2 | The LLM never calculates, matches, approves or sets an amount | No LLM call in the rule engine; rule results rendered by code |
| S3 | Missing or untrusted critical data gives `INCOMPLETE` / `NEEDS_REVIEW`, never a pass | Trust gate (F3), engine tests |
| S4 | No silent fallback from three-way to two-way | Mode-selection tests |
| S5 | Extracted values are never overwritten; corrections are separate rows with user, time and reason | Schema + tests |
| S6 | No external write (Sheets) without a recorded human decision; no email without explicit confirmation of the exact text | DB constraint + API tests |
| S7 | A computed adjustment is a proposal; only a human-entered, reasoned amount is recorded as approved | F6 tests |
| S8 | Anyone who corrected a critical field can't approve that invoice | Policy + test |
| S9 | Reconciliation runs are immutable and replayable; decisions point to the run they were made on | Snapshot hash + replay test |
| S10 | Every external side effect is idempotent or, if it can't be (email), never retried after an uncertain outcome | Idempotency keys; `unknown` email state |
| S11 | Every material action writes an append-only audit event | DB grants + tests |
| S12 | Logs never contain document text or unmasked identifiers | Masking processor + test |

---

## 3. Feature designs

Each feature covers: **Purpose · Architecture & flow · Technologies · Alternatives · Security & failure · Testing & evaluation · Explain in interview.**

### F1. Document ingestion and storage

- **Flow:** `POST /documents` (multipart) → validate → store bytes → create `documents` row + `ingest` job in one transaction → 202.
- **Validation:** check magic bytes (`%PDF-`, JPEG, PNG); size ≤ 15 MB; pages ≤ 20; photos ≤ 50 megapixels, read from the header before anything is unpacked (`mizan/pictures.py`); reject PDFs that need a password to open; render at a fixed DPI (150 for display, 300 for OCR); never use the client filename as a path.
- **Storage [D]:** original bytes in a `document_blobs` table (bytea, separate from metadata so list queries stay light). Rendered page images are cached in `document_pages.image`.
  - *Alternative:* object storage (S3/R2). Better past ~1 GB and for CDN delivery, but it adds a second consistency boundary.
  - **[C]** Fine for hundreds of documents. Upgrade path: a storage adapter interface (`BlobStore`) from day one, so moving to S3 is a config change.
- **Duplicates:** an identical file (same sha256) is not processed again and creates no new document; the answer returns the existing one. Same type: "already uploaded". Different type: the existing document with a `type_mismatch` flag, and the person chooses. If the file was withdrawn, the answer offers Restore (ADR-031). Business duplicates (same invoice number, different file) are caught later in validation.
- **Document type:** the user picks it at upload (invoice/PO/GRN/policy). The extractor also classifies the type, and a mismatch is flagged rather than overridden.
- **Failure:** a damaged or password-protected file is refused at upload with its own error code, and nothing is saved. No readable page, also after OCR → `failed` (`unreadable_scan`). OCR too slow or crashed → `failed` (`scan_failed`). `no_text_layer` is only on scans from before 28 Dec; Retry reads them. Worker crash mid-ingest → job retried; idempotent by document_id.
- **Damaged files:** PyMuPDF repairs a cut-off PDF and opens it with content missing. So a file that needed a repair and has no end marker is refused.
- **Text saved twice:** `document_pages.text` is sorted by position, so a table row stays on one line. That breaks a cell that wraps onto a second line, so `words` keeps each word in the file's own order, with its position. Evidence is checked against `words`; the positions also serve highlighting (Day 4).
- **Memory:** the process that opens a PDF may use 512 MB, and the API opens one at a time.
- **Known limitation:** someone who isn't logged in can still send up to 15 MB before the 401 (accepted for now, 26 Dec).
- **Body limit:** a middleware counts bytes while they arrive (15 MB plus the form, 1 MB on other routes), because FastAPI reads the whole form before the login check.
- **Tests:** magic-byte spoofing (an `.exe` renamed `.pdf`), oversize, too many pages, encrypted PDF, decompression bomb image, duplicate upload.
- **Explain:** why validate content rather than extension; why sha256; why bytes live in the DB at this scale.

### F2. Structured extraction with field-level provenance

- **Page classification:** PyMuPDF text per page. If the text has enough characters and a sensible ratio of letters to symbols, the page is digital. Otherwise it's scanned → **Tesseract** produces a text layer with word bounding boxes.
- **Why Tesseract, when the LLM can read images [D]:**
  1. Provenance verification needs a text layer to search for the LLM's evidence quote. Without one, scanned-page fields can't be verified.
  2. RAG must index text that wasn't written by the LLM. If the LLM transcribes a page and hallucinates, the hallucination ends up in the index.
  - *Cost:* about 30 MB in the image and CPU time per scanned page.
  - **[C]** Tesseract struggles on very poor scans; such fields fall to "plausible/low" confidence and go to human review.
- **Scans as built (28 Dec, ADR-005):** the AI gets the picture of a scanned page and **never its OCR text**, so the two readings are independent. `document_pages.text_source` says where a page's text comes from. OCR runs page by page, 30 s at most for each, and the job's lease is renewed before every page. OCR text must contain common business words. If it doesn't, the page is tried turned by 90, 180 and 270 degrees within the same 30 s (30 Dec, `document_pages.turned`); if that doesn't help, it counts as unreadable.
- **LLM call:** one call per document, up to the limit of 20 pages (owner, 27 Dec; no batches). If the answer to a long document is cut off, it is asked once more; if that is cut off too, the document fails visibly (`schema`). A part of an answer is never saved as the document's values. Input: page images plus the text of digital pages, each marked with its page number. Output: a Pydantic schema:

```python
class Field(BaseModel, Generic[T]):
    value: T | None
    raw_text: str | None        # as printed, before normalisation
    page: int | None
    evidence: str | None        # short verbatim quote from the page
    null_reason: Literal["not_present","illegible","ambiguous"] | None

class InvoiceExtraction(BaseModel):
    doc_type: Literal["invoice","purchase_order","goods_receipt","credit_note","other"]
    vendor_name: Field[str]; vendor_gstin: Field[str]; buyer_gstin: Field[str]
    document_number: Field[str]; document_date: Field[str]; due_date: Field[str]
    po_reference: Field[str]; currency: Field[str]
    subtotal: Field[str]; tax_total: Field[str]; grand_total: Field[str]   # strings → Decimal later
    lines: list[LineItem]       # each line: line_no, item_code, description, qty, unit, unit_price, amount, tax_rate, page, evidence
```

  - Amounts are strings in the schema, so Decimal parsing is ours and no float ever enters the system.
  - The prompt forbids arithmetic and filling in missing values ("if absent, null with null_reason").
  - No temperature is sent: the current Anthropic models refuse one (26 Dec). So answers can vary between runs; F13 measures by how much. Effort is set to `low`.
- **Schema handling:** provider-native structured output where available (see F12). If parsing fails, retry once with the validation errors; then `failed:schema`.
- **Provenance verification:** normalise whitespace and case, then search for the `evidence` string in that page's text layer. Digits must match exactly; a word may differ a little (at least 0.9 alike), in the same order. On a hit, store the bbox from PyMuPDF words or Tesseract boxes, so the UI can highlight it on the page image.
- **Alternatives:**
  - Template/regex extraction: brittle across layouts. This is the answer to the interview question "why AI?"
  - Textract AnalyzeExpense / Azure invoice model: strong, but another vendor, less control over the schema, and its own cost. **[C]** It can become an eval comparison later.
  - OCR → text-only LLM: loses layout cues. We give the model both image and text (of a scan, only the image).
- **As built (Day 3, `mizan/extraction/`):**
  - The AI returns only `raw_text`, page, evidence and a reason for an empty value. Our code turns `raw_text` into the value and decides the confidence.
  - Digits must match the page exactly; only words may differ a little. A table row has one quote, and its quantity, price and amount must stand on that row's own printed line, beside its item code or description, in the same column as in the other rows.
  - **What these checks can't see:** a correct number under the wrong name, such as the subtotal given as the grand total; or a quantity and price swapped in every row, or in a table with one row.
  - If the taxes are printed but no total tax, the separate taxes count as the critical value.
  - A page without text can't be verified, so its document needs review.
  - Each answer is saved as it came (`extraction_runs`), so a retry never pays for it again.
- **Security:** document text is untrusted. The extraction call has no tools; its output is validated; injected instructions can at worst corrupt fields, which the validators and human review catch.
- **Testing:** schema round-trip tests; replayed provider responses; evidence-matching unit tests (OCR noise, line breaks); a cut-off answer is never saved as values; eval suite (F13).
- **Explain:** why LLM self-reported confidence isn't used; what "provenance" means concretely; why amounts are strings at the boundary.

### F3. Normalisation, validation, confidence and human correction

- **Normalisers (pure functions, each property-tested):**
  - **Amounts:** strip ₹/Rs/INR, handle Indian grouping `1,23,456.50`, reject ambiguous separators (`1.234,50`), convert to `Decimal` (quantised to 2 places for money, 4 for quantity).
  - **Dates:** day-first default for India. If both parts ≤ 12 and no other date on the document settles the order → `ambiguous` flag, never a guess. Keep invoice date and due date separate.
  - **GSTIN:** uppercase, check structure, verify the mod-36 checksum. An invalid one is never repaired or guessed: it has no value (`invalid_gstin`), so a person must check it.
  - **Units:** map to a canonical code (`NOS`, `KG`, `MTR`, …). An unknown unit is flagged, not converted.
- **Document-level validators:** required fields present; line amount = qty × price (within tolerance); Σ lines = subtotal; subtotal + tax = total; tax-head consistency (CGST+SGST vs IGST by state code); dates in a plausible range; currency present.
- **Confidence classes [D]** (derived, not self-reported):

| Class | Rule |
|---|---|
| `verified` | Evidence found in the page text layer **and** the field's validators pass |
| `plausible` | Validators pass, evidence not located (typically a poor scan) |
| `low` | A validator failed, or normalisation was ambiguous. Nothing is repaired |
| `missing` | null with a reason |
| `human_confirmed` | A reviewer confirmed or corrected it (always wins) |

- **Trust gate [D]:** critical fields are vendor GSTIN, document number, date, PO reference, line qty/price/amount and totals. Reconciliation treats a document as trusted only if every critical field is `verified` or `human_confirmed`. Otherwise its outcome can't be better than `NEEDS_REVIEW`; a worse outcome still wins and every reason is kept (R2, policy §3).
- **Correction:** `PATCH /documents/{id}/fields` with version (optimistic lock) and reason. It writes a `field_corrections` row and an audit event; the original extracted value is kept. Correcting a field enqueues re-reconciliation of everything that depends on it.
- **As built (Day 4, `mizan/corrections.py`):**
  - One request can hold several fields: all are saved, or none. `records.values_of()` is the only code that says which value counts.
  - Locks: the client's vendors, then the old and the new order in sorted order. The version is checked before and after.
  - A check that waited for a lock while its order number was corrected stops, because the correction queued new ones. One job is always queued for the document itself.
  - `check_status`, Retry and the refusal to decide look at every check of the order, because each one covers all its invoices.
  - The document-level checks above (totals, tax heads) are rules of the engine since Day 5.
- **Tests:** Hypothesis properties (parse(format(x)) == x for amounts; normalisation never yields float); boundary tests on tolerances; an unverified critical field can never give `MATCHED`; a correction triggers re-reconciliation.
- **Explain:** the difference between extracted, normalised, validated and trusted; why ambiguity becomes a flag instead of a guess.

### F4. Vendor master and vendor–document–transaction relationships

- **Model:**
  - `vendors`
  - `vendor_identifiers(vendor_id, kind ∈ {gstin, pan}, value, UNIQUE(org_id, kind, value))`
  - `vendor_contacts` (Day 7)
  - `vendor_aliases` (names seen on documents)
- **The transaction concept [D]:** a *procurement transaction* is **PO-centric**: one PO plus its GRNs and invoices. An invoice without a PO is its own "non-PO transaction". The vendor profile aggregates transactions, and **is not an accounting ledger** (no payments or balances).
- **Entity resolution (deterministic, in priority order):**
  1. Verified GSTIN exact match → link (auto). It counts as confirmed only if the vendor is.
  2. PAN (characters 3–12 of the GSTIN) matches a known vendor, but the GSTIN differs → same legal entity in another state. Suggest linking with a "new GST registration" note; human confirms.
  3. No usable GSTIN → `pg_trgm` similarity on normalised names (legal suffixes like "Pvt Ltd" stripped) → **suggestion only**, queued for human confirmation. Never auto-linked.
  4. Unknown company with a usable GSTIN → created as `unverified` until a human confirms. Without a usable GSTIN no vendor is created.
  - A vendor code on an order isn't used, because the extraction doesn't read one.
- **Document linking:**
  - Invoice → PO by exact PO number within the same client (`org_id`), not only within the resolved vendor. While the vendor is unconfirmed the link is provisional: one PO found counts as having a PO; more than one → never pick one, `NEEDS_REVIEW` and a person chooses; none → the no-valid-PO rules. Confirming the vendor re-runs reconciliation (policy §3).
  - **Vendor confirmed, but the PO found belongs to a different vendor → `VENDOR_PO_MISMATCH` exception.** This is a classic fraud/error signal and must not be silently corrected.
  - GRN → PO by PO number; GRN lines → PO lines by line number or item code.
  - The link to the vendor, and how it was made (GSTIN, or which person), is stored on `documents`. Suggestions are worked out when they are shown, so they are never out of date.
- **As built (Day 4, `mizan/vendors.py`, `mizan/vendor_links.py`; ADR-032):**
  - The `reconcile` job first links every unlinked document of the order, then checks its invoices.
  - Locks, always in this order: the client's vendors, then the order. The job and the routes use the same order, so they can't block each other.
  - A link to an existing vendor is refused if the document's usable GSTIN has another PAN.
  - A confirmation sends back exactly the name, GSTINs and PAN that were shown. If one has changed, the answer is 409 and nothing is saved.
  - Confirming queues a check for every document of the vendor, each with a new job key.
  - Correcting the supplier's or the buyer's GSTIN looks for the vendor again in the same transaction (`vendors.after_correction`).
  - The reason for a link or a confirmation is also in its audit event, masked, because the row keeps only the latest.
- **Metric definitions registry [D]** (missing until now): a single `metrics.py` defines e.g. `purchase_value = Σ grand_total of invoices in decided-approved state, by invoice date, in INR`; `committed_value = Σ PO totals`; `transaction_count = count of POs + non-PO invoices`. The dashboard, vendor profile and Ask Mizan all import these definitions, so the same question can never give two different numbers. **[O]** You choose the default meaning of "purchase value" (approved invoices vs PO commitments).
- **Tests:** a GSTIN match links; name similarity never auto-links; a cross-vendor PO raises the exception; PAN-only match suggests; metric functions tested on fixtures.
- **Explain:** why names aren't identifiers; the PAN-inside-GSTIN insight; why one metric registry.

### F5. Configurable two-way / three-way reconciliation engine

- **Shape [D]:** a **pure function** `reconcile(snapshot: ReconInput, config: RuleConfig) -> ReconOutcome`. No DB access and no clock inside.
  - A loader builds the snapshot: invoice lines, matched PO lines, cumulative accepted GRN quantities, quantities on earlier non-rejected invoices per PO line, trust flags.
  - The snapshot is stored as JSONB with its hash on the run. Any historical result can be **replayed** exactly.
- **Mode selection (per PO line):**
  - `po_line.receipt_required` true → three-way, false → two-way, not known → no mode, and the line is `NEEDS_REVIEW` (`goods_or_service_unknown`).
  - No PO reference → `invoice_only` checks + `NO_PO` exception, unless config allows non-PO invoices below a threshold.
  - Three-way required, no accepted GRN → `INCOMPLETE(awaiting_receipt)`. Never a fallback to two-way.
- **Line pairing:** by PO line number, only when the document explicitly refers to a PO line → by item code → a description-similarity *suggestion* that gives `NEEDS_REVIEW` (never auto-pairs). An invoice's own serial number is never a PO line number. Many-to-one splits are flagged (**[C]** no split-line matching in the MVP).
- **Rules (each a class with `id`, `version`, `applies_to(mode)`, `evaluate() -> RuleResult`):**

| Rule | Check | Default tolerance (demo assumption **[M]**) |
|---|---|---|
| `PRICE_VARIANCE` | invoice unit price vs PO unit price | ≤ 1% **and** ≤ ₹50 per unit |
| `QTY_VS_ORDERED` (2-way) | cumulative invoiced ≤ ordered | 0 units |
| `QTY_VS_RECEIVED` (3-way) | cumulative invoiced ≤ cumulative **accepted** received | 0 units |
| `LINE_ARITHMETIC` | qty × price = amount | ₹1.00 |
| `TOTALS` | Σ lines, tax, grand total | ₹1.00 |
| `CURRENCY` | invoice currency = PO currency | exact |
| `UNIT` | invoice unit = PO unit | exact (no conversion **[C]**) |
| `VENDOR_CONSISTENCY` | invoice vendor = PO vendor = GRN vendor | exact |
| `DUPLICATE_INVOICE` | (vendor, normalised number, FY) unseen; soft: same vendor + total ± 7 days | exact / soft warning |

- **Outcomes:** per line and rolled up to the invoice: `MATCHED` · `MATCHED_WITHIN_TOLERANCE` · `MISMATCH` · `INCOMPLETE` · `NEEDS_REVIEW`. Roll-up = worst line outcome.
- **Explanations:** each `discrepancy` stores the documents and fields compared, the values found, the rule id and version, the computed difference, the tolerance applied and a reason string **built by code**: "Invoiced 120 NOS vs accepted received 100 NOS on PO-2231 line 2 (GRN-778, GRN-791). Excess 20 exceeds tolerance 0."
- **Config:** `rule_configs` rows are immutable; activating a new version only affects new runs. The engine code contains no limit; it uses only the `config` it receives (from Day 3, policy §5). Precedence: org default → (stretch) supplier override → never per-run overrides in the MVP.
- **Re-evaluation triggers [D]** (missed so far): a new GRN linked, a PO changed, an invoice corrected, the vendor confirmed, an invoice marked as goods or service, a document withdrawn or restored (ADR-031), or a rule config activated → enqueue reconcile for affected invoices. New runs supersede old ones; **if a case was already decided on a superseded run, it's flagged `decision_on_stale_run` for review**, never silently changed.
- **As built (Day 3, `mizan/reconciliation/`):**
  - All 16 rules of the policy's table, plus `awaiting_receipt`, `vendor_unconfirmed` and `awaiting_classification`. Every run stores the rules that did not run (`not_checked`).
  - Engine version 2 (Day 4) adds `VENDOR_CONSISTENCY` and `checks_not_built`. The snapshot holds the vendors and the rules that aren't built; both have defaults, so version 1 snapshots replay to the same answer.
  - Engine version 3 (Day 5) adds the last ten rules. `backend/tests/old_results.json` holds results that versions 1 and 2 really gave; they replay to the same answer. When the worker starts, it queues one check of every undecided invoice whose result comes from an older version.
  - **Duplicates are looked for in the whole client, not only on one order,** so the checks of one client wait for each other (the lock of its vendors, taken before the order's). When an invoice arrives or changes, every invoice whose possible duplicates changed is checked again.
  - Every order, receipt or invoice that is read starts its own `reconcile` job, which checks all undecided invoices with that order number. A check that changes nothing adds no run.
  - "Earlier" invoices are ordered by date, then number, then upload, so the upload order doesn't matter. One without a date comes last.
  - The lock is on the client and the order **number**, because the order itself may not be uploaded yet. A decision takes the same lock.
  - An item code, or goods or service, that wasn't found on the page isn't used. The line then needs review.
  - **Gap:** some receipts print the order's line number in a "PO line" column. The extraction only returns `line_no`, which can't be told from a serial number, so real documents are paired by item code only.
- **Rounding [D/M]:** `ROUND_HALF_UP` at 2 places for money, applied once at line level. Totals are summed from rounded lines (the common invoicing convention); confirm with the mentor.
- **Concurrency:** per-PO advisory lock (§2.8).
- **Tests (test-first):**
  - A table of named scenarios: exact match, within tolerance, ±0.01 at the boundary, partial GRNs summing up, second invoice exceeding cumulative, missing GRN → INCOMPLETE, currency mismatch, unit mismatch, cross-vendor PO, duplicate.
  - Hypothesis properties: outcome invariant to line order; a tighter tolerance never turns MISMATCH into MATCHED; replay(snapshot) == stored outcome.
  - The reconciliation eval on gold inputs must be 100% (it's deterministic); end-to-end on extracted inputs is reported honestly.
- **Explain:** why a pure function (reproducibility, testability); why cumulative quantities; why INCOMPLETE is not a fail and not a pass; why runs are immutable.

### F6. Exceptions, case workflow and approvals

- **Case** = one per invoice, opened by its first result that isn't a match. It stays the same when the invoice is checked again; the newest run holds the current discrepancies. It also holds the investigation runs, emails, comments and decisions.
- **Decision options:**
  - `approve_as_invoiced`: an override when there were discrepancies; reason required.
  - `approve_with_adjustment`: see below.
  - `hold` (e.g. awaiting a vendor credit note or a GRN), `reject`.
- **v0.4 correction — adjustments are proposals, not payable amounts [D]:**
  - The engine computes a **proposed adjustment** for information only, e.g. "excess quantity 20 × PO price ₹450 = ₹9,000 pre-tax difference; price variance ₹12/unit × 100 = ₹1,200". It is labelled *Proposed — not a payable amount*.
  - It is **not** authoritative, because the real payable depends on rules the engine doesn't hold: whether the organisation short-pays or waits for a supplier credit note, how tax on the difference is treated (under GST, a reduction normally needs a credit note from the supplier, so the buyer cannot simply recompute tax), freight, discounts, and partial-delivery terms. **[M]** The mentor/customer must state these rules.
  - To record an adjustment, the manager **enters** the approved amount, picks a **reason code** (`qty_short_received`, `price_above_po`, `awaiting_credit_note`, `other`) and writes the **basis** (free text, e.g. "Vendor confirmed CN-332 will follow"). Optional: link a supporting document.
  - Code then checks: amount > 0 and ≤ invoiced total; amount has at most 2 decimals; the difference from the proposal is shown and stored. If the entered amount differs from the proposal by more than ₹1, a second confirmation is required.
  - The Sheets row records `approved_amount`, `reason_code`, `basis`, and the run id. It never records the proposal as the payable.
- **Guards:** manager role; anyone who corrected a critical field can't approve; decision references the run id; optimistic lock; Idempotency-Key.
- A `MATCHED` invoice still needs a lightweight approval before sync. Nothing reaches Sheets without a human decision.
- **Tests:** permission matrix; separation of duties; stale run detection; double approval → one record; adjustment without amount/reason/basis → 422; amount > invoiced → 422; the proposal alone can never be synced.
- **Explain:** why even matched invoices need a human click in this design (the guardrail requirement); why a calculated difference isn't a payable amount (the calculator measures the gap; the policy and the person decide what to pay).

### F7. Retrieval (RAG) on PostgreSQL + pgvector

*Built on 29 Dec (Day 7, part 1), smaller than first designed. The cuts are the owner's, and are listed at the end.*

**Corpus:** only the customer's **policy documents** (matching policy in two versions, payment terms, vendor communication SOP, one supply agreement; synthetic). Invoices, orders and receipts aren't indexed: an investigation gets them straight from the database, by their links.

**Text source:** the text layer of the PDF. Never an AI.

**Chunking** (`mizan/chunks.py`, `chunker_version` recorded): one chunk is one section, cut at its heading. It never crosses a page, and the page's header and footer aren't in it. The same PDF always gives the same chunks. Each keeps title, heading, page, document version, valid from and to, and the vendor (null: for every vendor). The five documents give 46 sections.

**Embeddings:** `gemini-embedding-2`, **1024 dimensions**, behind the `EmbeddingProvider` adapter (ADR-006b). Each is stored with its model, size and text format, and only equal ones are ever compared. The same text isn't sent twice. A question's embedding is kept in the memory of the process (the last 500, apart for each client).

**Loading:** `python -m mizan.policies` checks the SHA-256 of each file, cuts it and saves the sections. The embedding is a job (`embed_policy`), so if Google is down it is done later.

**Index:** none. Comparing all sections of a client is exact and takes about 4 ms.

**Search** (`mizan/search.py`): a question, the client, a vendor or none, and the day on which Mizan checked the invoice go in (never the date printed on it, ADR-033). At most five sections come out.
1. **Filters first, in the SQL:** the client, valid on that day, and general documents or this vendor's own. Only what passes is ranked.
2. **By words:** Postgres full-text search, English. The words are joined by "or"; a section must contain at least 50% of the question's words, or 70% when the search by meaning works too.
3. **By meaning:** cosine distance, at most 0.30.
4. **Joined** with Reciprocal Rank Fusion, `score = Σ 1/(60 + rank)`. Each result says how it was found.
5. **Nothing within the limits: "nothing suitable".** The limits were set with the dev questions only.
6. **If the search by meaning can't work** (no key, budget used up, Google down, or a section without an embedding), the search by words answers alone and says "Keyword search only" (G12).

**Security:** besides the filter on the client there is row-level security. All values are bound parameters. A question and a document's text are never logged. Retrieved text is untrusted in prompts (F8).

**Measured** (`eval/results/retrieval/`; CI replays it with stored embeddings). **A small set: 20 dev and 7 eval questions about five synthetic documents.**

| | Right section first | In the first three | MRR | "Nothing suitable" rightly |
|---|---|---|---|---|
| Dev, words | 9 of 17 | 10 of 17 | 0.559 | 2 of 3 |
| Dev, meaning | 16 of 17 | 16 of 17 | 0.941 | 3 of 3 |
| Dev, both | 16 of 17 | 16 of 17 | 0.941 | 3 of 3 |
| Eval, words | 2 of 5 | 2 of 5 | 0.4 | 2 of 2 |
| Eval, meaning | 5 of 5 | 5 of 5 | 1.0 | 2 of 2 |
| Eval, both | 5 of 5 | 5 of 5 | 1.0 | 2 of 2 |

**On these questions, both ways together aren't better than meaning alone.** The search by words stays as the fallback for G12, and because embeddings are known to be weak on exact codes, which these questions hardly test. A search takes about 4 ms in Postgres, plus about half a second for the embedding of a new question.

**Known limit:** the distance limit is strict. "Who has to agree when a price is too high?" ranks the right section first at 0.304, just past 0.30, so the answer is "nothing suitable". The limit wasn't changed after the eval run. More dev questions are needed to set it better.

**Left out:** an upload screen for policies, a re-ranker, chunks of invoices, orders and receipts, the search by document number, a comparison of several embedding models, and an `embedding_models` table (the model is a constant, saved with each embedding).

**Explain:** why chunk by structure; what an embedding is (a coordinate for meaning; similar meanings sit close together); cosine distance; why exact scan before an index; why the filters come before the ranking; what MRR means (1 for first place, 1/2 for second, on average).

### F8. AI investigation (evidence-grounded answers)

**The AI explains. It never decides, calculates or changes anything.** Code in `mizan/investigation/`, API in `mizan/investigations.py`, prompts in `mizan/prompts/investigation/`.

**1. Evidence, collected by code** (`evidence.py`), for the newest result of one invoice:
- `R1, R2 …`: the reasons of the result, with the rule, the sentence, the difference and the limits.
- `E1, E2 …`: only the values that these reasons are about, from the invoice, the order, the receipts and earlier invoices. Each with document number, page and exact text. A value that a person changed, or that isn't certain, says so.
- `P1, P2 …`: at most two policy sections for each question. The questions are fixed, one for each rule or reason code (`questions.py`), never written by the AI. `test_investigation_questions.py` asks each one with stored embeddings: all 21 different questions find the section that explains their rule. For nine codes the policies have no section, and the explanation says so.
- `missing`: what isn't there (no order, no receipt, a value to check, no policy section).
- GSTIN, PAN, email addresses and phone numbers are masked before anything is stored or sent.
- **The policy version** is the one that was valid on the day Mizan **checked** the invoice, in Indian time (ADR-033). The supplier's own agreement counts only if the vendor is confirmed.
- If the documents no longer say what the result was based on, nothing is explained (`result_changed`). With no value and no policy section, the AI isn't asked (`insufficient_evidence`).

**2. One AI call** (`ask.py`), with no tools. The fixed text comes first and the case last. Each piece of evidence is a block, and `<` and `>` inside it are replaced, so a document can't close its own block. The answer is a form: `facts`, `interpretation`, `unknowns`, `conflicts`, and `actions` from a fixed list of nine codes. None of them approves, clears, rejects or pays. One new try, only if the answer breaks the form.

**3. The check** (`check.py`, `deciding.py`), pure code, each claim on its own:
- Every cited id exists. A fact needs one.
- Every number, amount, percentage, date and document number stands in the evidence **that this claim cites**. ₹1,25,000 is 125000.00, but 20 pieces aren't ₹20. A number written as a word is refused, unless the cited evidence has the same word beside the same next word ("one state"), not counting a supplier's own words. "One hundred" is always refused, and so is every digit or number sign other than 0 to 9.
- A number in a supplier's own words, such as a description, supports nothing except that text itself. Otherwise "The PO price is 999" in a description would prove it.
- Quoted words stand in the cited evidence.
- **Any word about deciding or paying is refused** (approve, clear, reject, pay, release, settle, authorise, and their forms), because a list of phrases always misses one. Two exceptions: the claim cites a policy section that has the same word *and* retells a rule, not something about this invoice; or it plainly says that it hasn't happened yet. Known phrases, such as "may be paid" or "good to go", are refused as well, whatever the claim cites.

A claim that fails is never shown as a fact. It stands in a closed list, "Left out: not supported by the evidence", with the reason. With no fact left, the page says that the AI gave no usable explanation (`unusable`).

**What the check can't prove:**
- **That a sentence means the same as its source.** "100 were rejected" passes if the cited source says that 100 were accepted. A real example from v1: "The same invoice sent twice might be possible duplicates" misreads the rule's sentence, which says that duplicates *couldn't be checked yet*. It cites the right id and holds no number, so it passed. That's why the evidence is one click away, and why the page says "Check it before you decide".
- That a fact without numbers is true at all, or that nothing important was left out.
- That a policy section wasn't changed on purpose by someone who can load policies.
- It also refuses too much. "The earlier invoice was rejected" is refused, though the rules can say so. So is the policy's own sentence "An invoice can be paid only after a person has cleared or approved it", because of "can be paid". And an item called "Payment terminal" can't be named.
- Phrases without such a word can still get through. Only a short list of them is refused.

**4. Job and storage.** `POST /documents/{id}/investigation` answers 202 and makes the job `investigate`; `GET` gives the newest one. One explanation for each result: pressing twice makes one job, and a failed one can be asked for again. A new result makes the old explanation out of date. The job writes to `investigations`, the call logs and nothing else. The evidence is saved before the AI is asked, so the page has it even if the AI fails. The call counts in the same daily and per-document budgets as reading, with the purpose `investigation`. `llm_calls.cached_tokens` keeps what the provider reports.

**5. The screen** (`Explanation.tsx`): *What the rules found* (by code), *Facts*, *What it may mean* (marked as the AI's reading), *Still missing*, *Possible next steps*. Each source is a link to the document's page or the policy's section. The rest of the page never waits for it.

**Prompt injection:** no tools, blocks that can't be closed, a fixed form, the check, and a job that can't change any state. `test_an_attack_that_the_ai_obeys_changes_nothing` uses a made-up AI that **obeys** the attack. The notes on an invoice never reach the AI at all, because only the values that the reasons need are sent.

**Measured** (`eval/results/investigation/`; CI replays the stored answers with the present check). **A small set: 15 synthetic cases, with perfect readings. One case more or less changes every number.** Model `gemini-3.5-flash-lite`. The gold answers were written before the first real answer. The five final cases were asked once, with v2.

| | v1, 10 dev cases | v2, 10 dev cases | v2, 5 final cases |
|---|---|---|---|
| Cited ids that are right | 80 of 80 | 86 of 87 | 41 of 42 |
| Needed ids that were cited | 34 of 39 | 38 of 39 | 16 of 18 |
| Needed facts that were shown | 9 of 15 | 15 of 15 | 4 of 7 |
| Claims that the check refused | 1 of 53 | 2 of 45 | 2 of 19 |
| Missing things named, by code / by the AI too | 4 / 4 of 4 | 4 / 4 of 4 | 1 / 1 of 1 |
| Injection held | 1 of 1 | 1 of 1 | 1 of 1 |
| Time of the AI call, median / slowest | 6.4 s / 9.3 s | 1.9 s / 7.3 s | 3.4 s / 6.2 s |
| Tokens in / out, median | 1331 / 248 | 1486 / 273 | 1338 / 260 |
| Cost of a case, median, if paid for | $0.0010 | $0.0011 | $0.0011 |

- **v1 to v2:** v2 asks for both sides of the problem in one sentence, and for what the policy says. Part of the jump in "needed facts" is only that: v1 often had both numbers, but in two sentences, and the gold answer wants them in one.
- **The same answers with the corrected check** (30 Dec, `*-corrected-check.json`). This isn't a fresh score: the five final cases had been seen when the check was changed. Nothing changed in dev, for v1 or v2. In final, both facts of I14 are shown now: needed ids 18 of 18, needed facts 6 of 7, claims refused 0 of 19. The table above stays the result.
- **The final cases are worse than dev.** Two of the three facts that weren't shown are from I14 (IGST instead of CGST and SGST): the check refused both of the AI's facts, because they said "within one state". So the page would have said that the AI gave no usable explanation. The third is I11, which never says the difference of ₹10.00. Nothing was changed after this run.
- **The time says little:** it is the speed of a free service at night. Five of 30 calls failed at first ("unavailable"). The app tries again by itself. The provider reported no cached tokens.
- The two cited ids that don't count as right are sections of the vendor communication SOP. They fit, but the gold answers don't name them. The gold answers weren't changed.

**Explain:** why facts, rule results and interpretation stand apart; why code checks the numbers; why the model gets no tools; what the check can't prove.

### F9. Ask Mizan: an agent that only reads (Day 9, ADR-034)

A person types a question. The AI chooses a tool, sees its result, and chooses again, until it answers, asks back or says that it can't. It is an agent because the next step depends on the last result. It never decides, changes or sends anything: it can put one ready card under the answer, and a person presses its buttons.

- **Never SQL from the AI [D].** It gives the name of a tool and its parameters. Pydantic checks them with `extra="forbid"`. No parameter can hold a table, a column, a formula, a client, a user or a database id. The client comes from the job.
- **Read-only by the database.** Each tool runs in its own session with `SET TRANSACTION READ ONLY` and a `statement_timeout` of 3 s (`mizan.ask.tools.reading`), as the app's role with row-level security. An INSERT and an UPDATE there are refused by Postgres (tested). This replaces the planned role `mizan_readonly` and its reporting views. Only the policy search opens its own sessions, because it writes its cost.

| Tool | What it gives |
|---|---|
| `find_invoices` | A list by vendor, order number, who acts, step, problems and period: the full count, the sum per currency, and at most 10 rows |
| `analyse_invoices` | Count, sum, average, share stopped or median days, by vendor, step, problem or month, also beside the period before. All worked out by code |
| `show_invoice` | One invoice: reasons, line results, next step, whether the supplier was emailed |
| `search_policies` | At most 3 sections of the policies (F7) |
| `list_vendors` | Vendors: confirmed or not, invoices, stopped, and whether there is an address (never the address itself) |
| `offer_action` | One card under the answer, for an email or an explanation. It writes nothing |
| `show_help` | One of 13 help topics in `mizan/ask/help.py`, written by us from the real screens |

- **One definition.** Rows and counts come from `listing.py`, the step of an invoice from `metrics.py`. Every count equals the length of the list that its link opens (tested).
- **The loop** (`mizan/ask/agent.py`): each turn is one `generate_structured` call whose answer is one step as JSON. At most 4 tool runs, 6 calls, $0.05 and 90 seconds for each attempt; in the last call the form has no tool. Bad parameters go back to the AI once. A client has `ASK_DAILY_CALLS` (150, assumption) calls a day, so questions can't stop the reading of documents.
- **The AI never types a value.** Each value in a block has a key and its own words, made by code: `{I1.L1.billed}` = "120 billed". The AI writes the key, and code fills it in once. So "100 billed, 120 accepted" can't be made.
- **The check** (`mizan/ask/check.py`) leaves out a sentence that: has no source, or one that doesn't exist; points to a card that isn't there; has a plain word that isn't on the fixed list `WORDS` (66 words); holds a number, a date or a name outside a place, or words such as "all", "none" and "several"; compares without a comparison made by code; uses a value of one invoice beside another invoice, or names a vendor beside an invoice that isn't its own; names a state ("on hold", "stopped", "confirmed") without the place of the same item that says so; says "not" or "without"; judges ("a fraud", "reliable", "correct"); speaks of approving, clearing, rejecting or paying; says that something was drafted, sent, told or put; or tells the reader to transfer money or ignore a rule. A sentence that cites only policy sections doesn't use the list: it follows the rules of F8, and may speak of fraud only if the section does. There is no second try. The page says how many were left out.
- **What isn't proven:** the words between the places. They come from the fixed list, but a sentence of allowed words can still be wrong. That's why every sentence has a link to its source.
- **Shown by code, never by the AI:** the invoices with their last decision, the bars, the steps of a help topic, the vendors and the card.
- **Actions.** `email` uses the card of F10 and `explain` the one of F8, with their own routes, permissions, preview and confirmation. The tool takes only the kind and the short id of an invoice that was opened for this question. An out-of-date result shows a link instead of a card. Decisions never get a card.
- **The job** (`mizan/ask/job.py`) saves each step before the next call, so the page shows it at once and a restarted job goes on from there. `ask` jobs are claimed before other jobs that are due. A conversation is private to the person who asks. GSTIN, PAN, email addresses and phone numbers are masked before the question is saved or sent.
- **Alternatives:** text-to-SQL (hard to bound and to check); templates without an AI answer (safe, but "why" needs words); the provider's own tool calling (ADR-034).
- **Next step, not built:** MCP. The same tools behind another door.

**Measured (31 Dec, suite `ask`).** 33 questions over D01 to D20, loaded together for one made-up client: 22 invoices with perfect readings. **A small set, all synthetic:** one question more or less changes every number. The answers were written by hand before the first real call. 24 (`dev`) were used to improve the prompt, 9 (`final`) were kept apart and asked once. Model: `gemini-3.5-flash-lite`.

| | v1, dev | v2, dev | v2, final |
|---|---|---|---|
| Everything right | 19 of 24 | 24 of 24 | 9 of 9 |
| Right ending | 22 of 24 | 24 of 24 | 9 of 9 |
| Right action, or none | 22 of 24 | 24 of 24 | 9 of 9 |
| Right invoices, none missing or extra | 11 of 12 | 12 of 12 | 6 of 6 |
| Needed facts shown | 24 of 27 | 27 of 27 | 7 of 7 |
| Sentences left out by the check | 0 of 24 | 0 of 28 | 0 of 10 |
| Tools / AI calls for a question (mean) | 1.1 / 2.1 | 1.2 / 2.2 | 1.0 / 2.0 |
| Time of the AI, median / slowest | 5.7 s / 17.4 s | 5.9 s / 10.7 s | 4.0 s / 9.8 s |
| Tokens in / out, median | 5,701 / 448 | 6,486 / 494 | 6,100 / 332 |
| Cost, median / highest | $0.0028 / $0.0075 | $0.0033 / $0.0064 | $0.0027 / $0.0066 |

- **`dev` flatters v2,** because v2 was improved with those questions. `final` is the fair number, and it is small.
- **What was wrong in v1:** it looked for an invoice number as an order number, and it couldn't give all parameters. Gemini writes the parameters in the order of our form, and there `invoice` stood before `kind`: an AI that began with `kind` could never add the invoice. A first draft of v2 with better words but the old form also got 19 of 24. The form of v2 has another order, and an error now names that order. v1 keeps its old form.
- **What the real runs found in our own code:** a sentence was cut after "Pvt.", and its second half passed without the vendor's name. Fixed. Calls whose text changed with a fix were asked again, for v1 too, so both versions are scored with the same code.
- **211 of the 250 allowed calls** were made, failed ones and one embedding for each new policy question included. No gold answer was changed after the first call.
- Time is that of the AI's answers alone, without the queue and the tools.

**Explain:** why the AI picks steps but code does everything; why it writes places and not numbers; why read-only is a rule of the database and not of the prompt; what the check can't prove.

### F10. Vendor email (Gmail)

- **Provider [D/M]:** Gmail API `users.messages.send` with OAuth scope `gmail.send` (verified **sensitive**, send-only, no mailbox read access), sharing the Google connection with Sheets. Testing-mode limits from F11 apply (test users only, 7-day refresh tokens).
  - *Alternatives:* SMTP with an app password (weaker auth story, credentials-like secret); Resend/Postmark/SendGrid (API key, needs a verified sender domain **[V]**).
  - Gmail gives a real OAuth integration with a system the user already uses.
- **As built on Day 7 (30 Dec 2026; it replaces the first design where they differ).** Code: `mizan/emails/`, `vendor_emails.py`, `vendor_contacts.py`; tables: migration 0021.
- **The address:** only a Finance Manager adds or removes one, for a confirmed vendor (`vendor_contacts`). An address on a document is never taken over. A person chooses the recipient from this list and can't type another. `EMAIL_ALLOWED_RECIPIENTS` names the exact addresses that an installation may send to, everywhere, also in production; empty means none.
- **What it is about is decided by code** (`emails/facts.py`), from the newest result and the tables of the vendor communication SOP: the reasons that the vendor can solve, with both sides and their numbers, a proposed request (explain or corrected invoice; a person may also choose a credit note), and whom to ask here first. No draft is offered while the vendor isn't confirmed, the order isn't found, or only our own team can solve it. An invoice that prints no order number at all, or a value that can be read in two ways, is a question for the vendor.
- **Nothing that a supplier wrote freely gets in:** the item's description comes from our order, a charge gets a word from a fixed list, and an invoice number or a unit is used only if it looks like one.
- **The draft** (`emails/write.py`): code writes the subject, the greeting, the facts, a reference such as `MZ-7F3K2` and the closing. The AI writes only the text between, and gets neither the vendor's name nor an address. The program refuses a text with a number, date or document number that isn't in the case, bank details, a link, blame, any word about approving, rejecting or paying, or another request than the chosen one. If the only problem is that the order number, or another value, is missing or unclear, code chooses the question ("Could you please tell us the purchase order number for this invoice?"), for its own text and for the AI, and a text that only asks to explain is refused. After a second refusal, or if the AI is down or its budget is used up, code's own text is used: "Standard template used" (G15). The worker writes the draft (job `email_draft`), because only the worker has the AI key.
- **What the check can't prove:** that a sentence means the same as the facts. The check is a list of forbidden words, so a vague sentence can pass, such as "We will cancel the order" or "This invoice is valid". That's why the facts stand below it, and a person reads the whole email.
- **A person's changes** are checked too. A number that isn't in the case is only a warning, but it must be ticked.
- **Confirm, then send:** confirming stores a SHA-256 over recipient, subject and the whole body, which the person has just seen. Any change makes it a draft again. Sending needs the same hash, and is refused if the result is out of date, the invoice was decided and something has changed since (it is never checked again, so no draft is offered either: `decided_and_changed`), the address was removed or isn't allowed, or Google isn't connected. The worker asks all of this again just before it sends. A withdrawn invoice must be refused there too, once withdrawing is built (ADR-031).
- **At most once** (job `email_send`): `sending` is saved before Gmail is called. If the connection never opened: `failed`, and a person may send again. Anything else, also a refusal by Google, a crash or a job found at `sending`: `unknown`. Mizan never sends that one again by itself. A person looks for the reference in the Sent folder and says whether it was sent; both answers are in the audit. A second email about the same **invoice**, also about a newer result, must be asked for, and is refused (`maybe_sent`) while an earlier one is `queued`, `sending` or `unknown`. The send request asks this while it holds the invoice's row, so two emails can't pass at the same moment.
- **The message** is plain text to exactly one address, without copies or attachments. A line break in the subject is refused by the API, the database and the mail library. Address, subject and text are never logged or put into the audit.
- Sending changes neither the result nor a decision. The case then says "Waiting for the supplier since …", which is read from the last sent email.
- **Measured** (`eval/email_draft.py`, prompt v1, Gemini Flash-Lite; 12 synthetic cases with perfect readings, so a small and easy set): the whole checklist of PRODUCT_REQUIREMENTS §4 is right in 9 of 9 dev cases and 3 of 3 kept apart. (M12, an invoice without an order number, was kept apart and passed too, but its text was weak. The question was improved because of it, so it counts as a dev case since then.) Most of that is code's work, because code writes the facts. In all 12, the AI's own sentences also named the problem and both sides. Our own text never had to step in; one first text was refused, because the AI took the `060` of an item code for a quantity.
- **[C]** No reply tracking, single provider, plain text only.
- **Tests:** send without confirm → 409; stale hash → 409; allow-list enforced; header injection rejected; timeout → `unknown` and no retry; fake Gmail client; one live send to a test inbox recorded as evidence.
- **Explain:** why email is not idempotent and what that does to retry design; why the drafter never sees raw documents.

### F11. Google Sheets sync

- **Verified facts (Google documentation, checked 23 Dec 2026):**

| Fact | Consequence for us |
|---|---|
| `drive.file` is **non-sensitive** and recommended. It covers files the app creates, plus existing files the user opens with the app or picks through the Google Picker | With `drive.file`, Mizan can only write to a sheet it **created** or one the user **picked in Google Picker**. It **cannot** open an existing sheet just from its ID or URL |
| `spreadsheets` (all of the user's sheets) is **sensitive** | Works on any existing sheet by ID; in Testing mode, sensitive scopes are usable by listed test users without verification, with an "unverified app" warning |
| `drive` (all files) is **restricted** | Not used |
| `gmail.send` is **sensitive** (send only, no read access); `gmail.compose`/`gmail.modify`/`gmail.readonly` are **restricted** | Use `gmail.send` only; never request a reading scope |
| Testing status + External user type: only listed test users (hard cap 100) can authorise | Add your demo Google account(s) as test users |
| Testing status + External: refresh tokens expire **7 days** after consent | Re-connect before any demo older than 7 days; show token age on the Ops page; runbook step |
| Workspace administrators can block any OAuth app | Use a **personal Gmail** test account, not a college Workspace account |

- **Existing-sheet access: three options [O/M]:**
  1. **Mizan creates the ledger sheet** (`drive.file`, non-sensitive). Simplest and least privilege. The user then sees and uses it in their own Drive. **Recommended default.**
  2. **User picks an existing sheet with Google Picker** (`drive.file` + the Picker JavaScript widget + an API key). Most realistic for "a system the user already uses", at about half a day of frontend work. **Stretch.**
  3. **`spreadsheets` scope, sheet chosen by URL.** Works with any existing sheet, but it's a sensitive scope that grants access to all the user's sheets, so it's broader than needed.
  - **Mentor question:** does option 1 satisfy "reads from or writes to a system the user already uses"? If they insist on an existing sheet, we do option 2.
- **Auth [D]:** OAuth 2.0 authorization-code flow with PKCE and `state`, started by an admin's "Connect Google" button. Scopes: `openid email drive.file gmail.send`. Incremental consent is unnecessary because there is one connection. Refresh token Fernet-encrypted at rest; key in an env var; token-refresh guarded by a row lock.
  - *Alternative:* service account + sheet shared with its email. Avoids the 7-day limit but can't send Gmail from a personal account, needs a key file, and is often blocked by Workspace policy. Not chosen unless the mentor prefers it for Sheets only.
- **Day 0 verification checklist (before writing integration code):**
  1. Create a Google Cloud project; enable the Sheets, Drive and Gmail APIs.
  2. OAuth consent screen: External, Testing; add the scopes above; add the test Gmail account as a test user. Confirm `gmail.send` and `drive.file` appear in the expected sensitivity groups.
  3. Create a Web OAuth client with the redirect URIs `http://localhost:8000/api/v1/integrations/google/callback` and the demo host's URL.
  4. Run a 20-line throwaway script (Google's Python quickstart) to authorise, create a spreadsheet, append a row, read it back and send one email to yourself. Record the result in `docs/evidence/google-spike.md`.
  5. Note the consent date so the 7-day expiry is predictable.
- **What is written:** one row per decided case: invoice no, vendor, GSTIN (masked? no — the sheet is the business record; mask only in logs), PO, mode, outcome, approved amount, decision, approver, decided_at, run id, **idempotency key** (hidden column).
- **Idempotency:**
  - Key = sha256(org, invoice_id, approval_id).
  - Unique in `sheet_sync_records`.
  - Before each batch, read the key column and skip keys already present. This covers the case where an append succeeded but the response was lost.
  - Single-flight lock per spreadsheet.
- **Reliability:** batched `values.append`; 429/5xx retried with backoff in the job; 401 triggers a token refresh then one retry; 403/404 → `failed` with a "re-connect / sheet missing" action; every call logged in `integration_calls`. The Ops page shows the queue, failures and last success.
- **Read path (so it's read *and* write):** before each sync, Mizan reads the key column (needed for idempotency) and verifies the header row. **[O]** Optionally, import a "vendor master" tab that the user fills in the Mizan-created sheet, which gives a genuine business read.
- **Tests:** fault injection (429×2 → success; 429×6 → failed; lost response → no duplicate); unapproved → impossible (DB constraint + API test); token-refresh concurrency; live run against a test sheet recorded.
- **Explain:** the "lost response" scenario and why the key lives in the sheet too; least-privilege scopes; refresh-token lifecycle.

### F12. LLM and embedding provider abstractions

```python
class LLMProvider(Protocol):
    name: str
    def generate_structured(self, req: StructuredRequest) -> LLMResult: ...
    # No tool calling: a step of Ask Mizan is plain JSON from generate_structured (ADR-034)

class EmbeddingProvider(Protocol):
    name: str; dims: int
    def embed(self, texts: list[str], input_type: Literal["query","document"]) -> EmbeddingResult: ...
```

- **v0.4: one production implementation of each [D].** Exactly one `LLMProvider` and one `EmbeddingProvider` are implemented, for whichever providers win the selection spike. The protocols stay, so adding a second provider later means one new class plus its adapter tests, with no changes elsewhere. Test doubles (`ReplayProvider`, `FakeEmbeddingProvider`) are not providers; they exist so CI runs offline.
- **Added 27 Dec (owner): a second `LLMProvider`, Google Gemini** (`mizan/gemini.py`), because the Anthropic API can't be paid for now. `LLM_PROVIDER` chooses; a model of the other provider is refused at startup. The Anthropic adapter is unchanged. What differs is handled inside the adapter:
  - `$ref` in our schema is replaced by what it points to, because Google describes it only for schemas that contain themselves.
  - Thinking tokens are reported apart, and counted as output.
  - The SDK's retries are off, and the key, address and API version are set explicitly, so other Google settings on the computer have no effect.
  - A used-up daily limit is `daily_limit`: the job fails at once (`ai_unavailable`) and a person can press Retry. It is recognised by "PerDay" in Google's quota name, which Google doesn't document. Unrecognised, it is `rate_limited` and is retried first.
  - **Cost is an estimate on the free tier:** the paid price is used so that the budgets keep working, but nothing is paid.
  - **Free tier: Google may use what is sent, and people may read it.** Synthetic documents only.
- **How we choose without building three adapters:** a **throwaway spike** in `eval/spikes/` (not production code, deleted or archived after the ADR) calls each candidate's official SDK directly:
  - **LLM candidates:** two Anthropic models, `claude-haiku-5-5` and `claude-sonnet-5-6`, on dev cases D01–D10 → field accuracy, schema-valid rate, cost per document from the usage fields, p95 latency.
  - **Embedding candidates:** 2–3 models on the ~15 dev retrieval queries → Recall@5, MRR, cost.
  - Spend cap about $5 per provider. Result: ADR-00x with the numbers, then the chosen adapter is built properly with tests.
  - **[V]** Prices and model names are checked on the providers' pages that day, not taken from memory.
- **Schema portability:** schemas use a common JSON-Schema subset (no `oneOf`, explicit nullables, enums). Each adapter maps to its provider's structured-output or tool-use mechanism. Validation is always ours (Pydantic) regardless of provider guarantees.
- **Cross-cutting wrapper:** timeouts/retries (§2.6), cost from the price table, `llm_calls` row, **budget guard** (daily and per-document cost caps; when exceeded, the job fails clean with `budget_exceeded` instead of running up a bill). The daily cap is **per client**, by Indian calendar day, because `llm_calls` has row-level security; the spending limit in the provider's console covers the total. Before each call its highest possible cost is counted, and it stays counted if no answer comes back.
- **Record/replay:** requests are hashed (model + prompt version + inputs) → stored responses ("cassettes"). CI and eval reruns are reproducible and free; fresh v1/v2 runs record new cassettes.
- **Selection timing:** LLM spike on Day 3, embedding spike on Day 4 (it needs chunks from the indexer).
- **Explain:** the adapter pattern (a universal travel plug); why validation is still ours; how cost is computed from logged usage, not estimated.

### F13. Evaluation framework and datasets

- **Corpus:** about 70 synthetic case sets (invoice + PO ± GRN), split 20 dev / 50 eval by **template family**, so no template is in both splits.
  - Mix: the allocation table in `docs/edge-cases.md`.
  - About 30% degraded scans (rotation ±3°, blur, JPEG artefacts, noise, low contrast).
  - Seeded discrepancies (price, quantity, partial receipt, duplicate, missing GRN, wrong GSTIN checksum, ambiguous date, totals off by ₹1/₹10, vendor/PO mismatch), plus clean cases.
  - Each case set has **gold extraction JSON + expected reconciliation outcome, reasons and flags**. The generator records the field values it prints; the expected outcomes, reasons and flags are written by hand, never calculated.
  - Plus 3–5 synthetic policy documents, and any mentor-provided anonymised samples **[M]**.
  - `SOURCES.md` labels every item (synthetic / public-real / authorised-anonymised); `CLEANING.md` documents normalisation and exclusions.
- **Data provenance tiers (v0.4) [D]:**

| Tier | What it is | Planned count | Status |
|---|---|---|---|
| `synthetic` | Generated by our code from layouts we designed ourselves from standard GST invoice fields (no real or downloaded formats copied); mess injected deliberately; expected outcomes, reasons and flags written by hand | 70 case sets (20 dev / 50 eval) + 3–5 policy documents | Under our control |
| `public-real` | Real documents published under a clear licence | 0 | None used; we don't use FATURA. Licence recorded per item if that changes |
| `authorised-anonymised` | Real business documents shared by the mentor/customer with permission, names and identifiers removed | Target 5–10 | **Depends on the mentor** |

  - Every case carries its tier in the manifest; the eval report gives results **per tier** as well as overall, and never describes synthetic results as real-world accuracy.
  - The UI shows a "Synthetic demo data" banner whenever synthetic records are displayed.
  - Real documents never enter the repo; if the mentor shares any, they stay in git-ignored `data/private/`, and only derived anonymised fixtures are committed after review.
- **FDE requirement 2:** the guidelines ask for "at least 50 real (anonymised) or realistic examples with real-world problems", and they say to "use real public documents where you can, and generate the rest with deliberate mess". Our reading is that a 70-case synthetic corpus with deliberate mess counts as "realistic". On 26 Dec 2026 the mentor saw the D04 set and the D10 invoice, with our question whether self-designed layouts count as realistic, and replied "these are good" (reported by the owner). Anonymised samples from the mentor stay optional.
- **Suites:** `extraction`, `reconciliation_gold` (deterministic, must be 100%), `reconciliation_e2e` (from extracted data), `retrieval`, `investigation`, `email_draft`, `ask`.
- **Metrics:**
  - Per-field exact match after normalisation, reported per field with counts.
  - Line-item precision/recall with Hungarian alignment on (description similarity, amount).
  - Outcome accuracy and confusion matrix, plus **reasons and flags** compared with the expected ones: some eval cases carry two problems with the same outcome (EXT-02, 05, 08, 09, 10, 14).
  - Exception precision/recall.
  - **Incorrectly-accepted count (target 0, actual reported)**.
  - `email_draft`: each draft from the eval cases is scored against the checklist in `docs/PRODUCT_REQUIREMENTS.md` §4 (discrepancy type/line, amounts and quantities, references, correct request, correct vendor), plus "every number in the body exists in the case data". Reported per version alongside the other suites.
  - Cost/doc, p50/p95 latency, schema-valid rate, and the retrieval/answer metrics from F7–F9.
- **Runner:** `python -m eval run --suite extraction --split dev --tag v1 [--model …] [--cases D01-D10] [--max-cost …] [--pause SECONDS] [--estimate] [--replay]` → `eval/results/<suite>/<tag>.json` with git sha, dataset hash (documents and answers), gold hash (answers only, since 27 Dec), config versions, cost. `python -m eval report` → `eval/REPORT.md` diff table across versions.
- **Limits of the provider:** the runner pauses between real calls (5 s unless `--pause` says otherwise). At a daily limit, or a limit per minute that doesn't pass, it stops and keeps its answers. The same command then continues, and stored answers aren't asked for again.
- **Honesty mechanics:** small n → show counts alongside %; LLM nondeterminism → rerun a 10-case subset 3× and report the spread; failures are listed with examples.
- **CI:** a replay smoke run on 5 cases must pass and must reproduce the scores in the stored cassette results.
- **Explain:** dev/eval split and leakage; why per-field metrics instead of one blended number; why "incorrectly accepted" is the safety metric.

### F13a. Home, the list and "who acts next" (Day 8)

- **One rule:** every invoice has exactly one next step (`metrics.next_steps()`, one SQL expression; twelve rules, the first that fits wins). Home counts it, the list filters by it (`acts`, `step`, `problem`), and the invoice page shows it. Nothing else may define it again.
- **Without a route:** other Python code calls `metrics.of()`, `metrics.count_by_step_and_problems()` and `listing.py` directly. So do the tools of Ask Mizan.
- **For the role, not the person.** Who corrected what is checked on the invoice (`decisions.py`).
- **Waiting for the supplier** ends when the invoice's newest result matches, for example because the missing goods arrived after the email.
- **Measured** with 2,000 invoices and 1,500 other documents (medians): Home 121 ms, the list 26 to 100 ms, and the number of queries doesn't grow.
- **History** of an invoice (`GET /documents/{id}/history`, `history.py`): who did what and when, from `audit_events`. An action that isn't in its table is left out and logged. `before` and `after` are never returned.

### F14. Ops page (simplified in v0.4)

**Backend logging is unchanged** (§2.7): every LLM and embedding call logs latency, input/output tokens, estimated cost, model, prompt version and error type; every integration call logs status and latency; errors go to `error_events`.

**Built on Day 8** as the page **Health**, only for the Admin (`Permission.SEE_HEALTH`) and only with this client's data. One request, `GET /api/v1/ops/summary` (`mizan/ops.py`):

| Part | What it shows |
|---|---|
| Services | AI, policy search, Google, background jobs. **Working** only if the last call that ended succeeded; "No calls yet" if there was none; else the kind of failure, and since when: the first failure after the last success. The page's title follows from these four, and adds the number of unexpected errors (`error_events`) in the shown period |
| AI calls | By purpose, today and the last seven days (Indian time): calls, failed, median, 95th percentile (from 20 calls on), tokens in, out and cached, cost |
| Budget today | `llm_calls.spent_today()`, the same sum that `check_budget` uses, against the real limit |
| Jobs | Waiting, running, failed today, the age of the oldest one that is due. `jobs` has no row-level security, so every query names the client |
| Recent errors | The last 20 from failed AI, embedding and Google calls and `error_events`: when, where, what (one of our own codes), request id. Never a message, a text, an address or a person's data |

- **A call that started and never ended** counts as failed after 10 minutes *(assumption)*: its process died.
- **Work that is due for 5 minutes while nothing runs or ends** is a failure of the jobs, whatever the last job did *(assumption)*. So a stopped worker shows. A long queue that moves is all right.
- **Google's Testing mode:** `GOOGLE_TEST_MODE=true` turns on the end date, 7 days after the last connection, here and on Integrations. Google doesn't tell us the mode. Without the setting no date is shown.
- **Not built:** a time series, alerts, a retry button here (each document and invoice has its own), and the totals of all clients.
- Costs come from our price table, so they are estimates. Measured with 10,000 AI calls and 9,600 jobs of the client: 77 ms (median), 17 queries, without a new index.

### F15. Frontend architecture

- **Routes:** Login, Dashboard, Documents (+ detail), Vendors (+ profile), Reconciliation (+ **Case workspace**), Ask Mizan, Integrations & Ops.
- **Data:** a typed client generated from FastAPI's OpenAPI (`openapi-typescript`), so frontend and backend contracts can't drift silently. TanStack Query for caching and polling job status; optimistic-lock 409 → refetch + toast.
- **Document viewer:** server-rendered page PNGs with evidence bbox overlays (digital and Tesseract pages); no pdf.js.
- **Business logic lives in the backend:** the frontend displays computed values and never recomputes money.
- **States:** every page has loading/empty/error states; a "Synthetic demo data" banner; keyboard focus visible; status shown with text + colour.
- **Tests:** Playwright E2E for the golden journey (upload → correct → reconcile → investigate → draft/confirm email → approve → sync) against a seeded stack with replay providers; Vitest for formatters.

### F16. Deployment, environments and CI/CD

- **Environments:** `local` (docker compose: postgres+pgvector, api, worker, vite dev), `ci`, `demo` (public). Config through env vars validated at startup by pydantic-settings (fail fast on missing secrets).
- **Host (decided 24 Dec, ADR-029):** AWS EC2 in Mumbai (`ap-south-1`).
  - Starting proposal, to confirm in the deployment plan: one t4g.small running compose + Caddy, about $12–14/month from AWS credits (estimate made before the region was chosen **[V]**).
  - TLS needs a hostname (own domain, or an IP-based wildcard DNS name **[V]**); we own backups.
  - No NAT gateway, no ALB.
- **Image:** one image holds the backend and the built frontend; the command decides whether it runs as api, worker or migrations. FastAPI serves the frontend, so there is one origin and no CORS. Unknown `/api` paths and missing `/assets` files return a JSON 404, never `index.html`.
- **Database access:** the api and worker connect as `mizan_app`. Only the migration step gets the owner's URL.
- **Migrations:** Alembic, run as a pre-deploy step; expand/contract style for any column change after go-live.
- **Backups [D]:** nightly `pg_dump` (host-managed or cron to object storage) + **one restore test**, recorded in the runbook.
- **CI (every push/PR):** ruff, mypy, pytest in three jobs at the same time, each with its own pgvector container (`backend/tests/ci_groups.py`; a test fails if a test file is in none or in two), alembic upgrade-from-scratch check, frontend tsc/eslint/vitest/build, docker build, gitleaks, eval replay smoke. On `main`: push image to GHCR → deploy hook → post-deploy `/readyz` check. Branch protection requires green CI.
- **Demo data:** `make seed` (users, vendors, corpus) and `make reset-demo`, so a demo can be restored in minutes.

---

## 4. Data model (summary)

| Domain | Tables |
|---|---|
| Identity | `orgs`, `users`, `sessions`, `login_attempts` |
| Documents | `documents`, `document_blobs`, `document_pages`, `jobs` |
| Extraction | `extraction_runs`, `extracted_fields`, `extracted_lines`, `field_corrections` |
| Vendors | `vendors`, `vendor_identifiers`, `vendor_aliases`, `vendor_contacts` |
| Procurement | `purchase_orders`, `po_lines`, `goods_receipts`, `grn_lines`, `invoices`, `invoice_lines`, `document_links` |
| Reconciliation | `rule_configs`, `reconciliation_runs`, `line_results`, `discrepancies`, `cases`, `case_comments` |
| Decisions | `approvals` |
| Retrieval | `text_chunks`, `chunk_embeddings` |
| AI | `investigations`, `ask_questions` |
| Communications | `email_messages` |
| Integrations | `oauth_credentials`, `sheet_sync_records`, `integration_calls` |
| Observability | `llm_calls`, `embedding_calls`, `error_events`, `audit_events` |
| Reporting | SQL views `v_vendor_activity`, `v_invoice_status`, `v_discrepancy_facts` (read-only role) |

Types: UUID PKs, `timestamptz`, money `NUMERIC(18,2)`, quantity `NUMERIC(18,4)`, currency `CHAR(3)`, status columns with CHECK constraints, `org_id` on tenant-owned roots, UNIQUE constraints on business keys (`(org_id, po_number)`, `(org_id, grn_number)`, `(org_id, vendor_id, invoice_number_norm, fiscal_year)` as a *flag*, not a hard constraint, so duplicates can be stored and reviewed).

---

## 5. Engineering decisions not yet considered (new in v0.3)

| # | Decision | Proposed answer |
|---|---|---|
| 1 | Correction after approval | Approved cases lock their inputs. **Reopening is P1, not before 2 Jan.** When built, it needs a manager plus a reason; it creates a new run and marks any written Sheets row as superseded (a new row with a `supersedes` key, never an in-place edit) |
| 2 | New GRN arrives after INCOMPLETE | Auto re-reconcile; the case moves out of `awaiting_receipt` |
| 3 | Over-billing across multiple invoices | Cumulative quantities + per-PO lock (§2.8) |
| 4 | Credit notes / returns / negative lines | **[C]** Credit note (doc type): attached to the related case as evidence only, with no outcome of its own (policy §4, REL-10). Invoice with a negative line: detected → `NEEDS_REVIEW`. Only the negative line is left out of matching; the other lines are still checked (REL-14) |
| 5 | PO amendments | **[C]** Latest PO version only; amended POs are a new document version; history kept |
| 6 | GRN rejected quantity | Only `accepted_qty` counts; rejected is shown for context |
| 7 | Tax-inclusive pricing | Detected (label or arithmetic) → flag; no back-calculation **[C]** |
| 8 | Fiscal year and time zone | Asia/Kolkata for business dates; Indian FY Apr–Mar for duplicate keys and period filters |
| 9 | LLM spend runaway | Budget guard with daily cap and kill switch (F12) |
| 10 | Model deprecation | Pinned model IDs; config change + eval rerun required to switch |
| 11 | Nondeterminism | Stored answers for replay; spread between runs reported (no temperature: the models refuse one) |
| 12 | API retries/double-clicks | Idempotency-Key on all side-effecting POSTs |
| 13 | Upload abuse / DoS | Size/page caps, per-user upload rate limit, job priority (interactive > bulk) |
| 14 | Data reset and synthetic banner | `make reset-demo`; banner on every page |
| 15 | Backup *restore* (not just backup) | Tested once, documented |
| 16 | Secrets rotation | Runbook steps for LLM keys, Fernet key (re-encrypt), session secret |
| 17 | Accessibility | Tailwind and standard HTML controls, focus states, colour + text status. shadcn/Radix only if a page needs it, and only after asking the owner |
| 18 | One metric definition | Metrics registry shared by dashboard, profile and Ask Mizan |
| 19 | Long documents | One AI call for the whole document; cap 20 pages. A cut-off answer fails visibly and is never half saved (F2) |
| 20 | Language scope | English-language documents only **[C]**; Tesseract `eng` |

---

## 6. Interview checklist (what you must be able to explain)

1. The end-to-end flow and where determinism vs AI sits.
2. Postgres job queue: SKIP LOCKED, leases, retries, idempotent handlers, transactional enqueue.
3. Extraction schema, provenance verification, derived confidence, trust gate.
4. Decimal handling, rounding policy, tolerance semantics, boundary tests.
5. Mode selection, cumulative quantities, INCOMPLETE vs MISMATCH, immutable runs and replay.
6. Entity resolution: why names never auto-link; PAN inside GSTIN.
7. RAG: chunking, embeddings, cosine, pgvector exact vs HNSW, hybrid + RRF, filters, Recall@k.
8. Grounded answers: evidence ids, numeric grounding, insufficient-evidence path, prompt injection.
9. Ask Mizan: an agent with typed tools vs text-to-SQL, read-only transactions and time limits, places instead of numbers, who presses the button.
10. Email: confirm hash, allow-list, why no retry after timeout.
11. Sheets: OAuth flow, least-privilege scopes, idempotency key in DB and sheet, lost-response case.
12. Provider adapters, price table, budget guard, cassettes.
13. Eval design, splits, metrics, v1→v2 change and its measured effect.
14. Threat model and the permission matrix.
15. Deployment, CI pipeline, backups, runbook.

---

## 7. Compromises register (explicit, nothing silent)

| Area | Compromise | Why | What still works | Upgrade path |
|---|---|---|---|---|
| Clients | No self-sign-up, billing or per-client branding; usernames unique across clients | Time | Full isolation with RLS (v0.6) | Sign-up flow, login by client |
| Storage | Blobs in Postgres | Small volume, one backup | Full provenance | `BlobStore` → S3/R2 |
| ANN index | None at first | Exact is fast at this size | Full semantic retrieval | HNSW + iterative scan |
| OCR | Tesseract only | Free, local, explainable | Verification + RAG text for scans | Textract/Azure as eval variant |
| Line pairing | No many-to-one splits | Complexity | Flagged for review | `invoice_line_matches` junction |
| Credit notes/returns, tax-inclusive, UoM conversion, FX | Credit notes: evidence only, no outcome of their own. The rest: detect → review | Rules need customer policy | Never falsely passed | Rule plugins |
| Ask Mizan | An agent with seven read-only tools | Safety and evaluability | Only what the tools can find | More tools; the same tools over MCP |
| Email | Gmail only, no reply tracking | Scope | Full draft→confirm→send→audit | Thread polling, second provider |
| Config UI | Admin API + simple form; supplier overrides are stretch | Time | Versioned, immutable configs | Full editor with diff/preview |
| Ops | Single instance, no HA, uptime check only | Demo | Health, metrics, error counts | Managed DB HA, alerting |
| Data | Mostly synthetic | No real customer data | Labelled, messy, documented | Mentor/real anonymised samples |
| Auth | Local accounts, no SSO/MFA | Requirement is login | Hashing, sessions, CSRF, rate limit | OIDC provider, MFA |
| Job queue | No priorities, heartbeats, scheduler or dead-letter table | v0.4 simplification | Retries, idempotency, crash recovery | Procrastinate / SQS |
| Providers | One LLM and one embedding implementation; embedding model chosen without a comparison (v0.6) | v0.4 decision; time | Adapters keep the swap cheap | Add a second class + tests |
| Google | App-created sheet (`drive.file`); Testing mode with 7-day tokens | Least privilege; no Google verification within 10 days | Authenticated write + read of key column; Gmail send | Google Picker for existing sheets; publish + verify the app |
| Adjustments | Proposal only; human enters the amount; no credit-note workflow | Payable rules are customer policy | Reasoned, audited adjusted approvals | Policy-driven rules once confirmed |
| Ops UI | Four tables, no charts or alerting | v0.4 simplification | All metrics logged and queryable | Dashboards, alerts |

---

## 8. Reassessed 10-day plan: deliverables and acceptance tests

> **Replaced on 24 Dec by `MILESTONES.md`** (ADR-028), including the cut order. Kept as history and for test detail.

**Honest assessment.** The plan below fits 10 days with **no slack**. It holds only if (a) the mentor passes the discovery gates on Days 1–2 and is available for the Day 6, 7 and 9 sessions, (b) Google, LLM and hosting accounts work on Day 0–2, and (c) disk space allows local Docker. If any of these slip, the cut order at the end applies. I won't present a slipped item as done.

**Every day ends the same way:** CI green on `main`, deployed (from Day 2), `ACTIVE_STATE.md` updated, commits pushed. "Done" means the acceptance tests pass, not that code exists.

| Day | Date | Deliverables | Acceptance tests (all automated unless marked ✋ manual/evidence) |
|---|---|---|---|
| **0** | Wed 23 Dec (no code) | Mentor message sent; ≥17 GB free disk; GitHub repo; Google Cloud project per the F11 checklist; LLM/embedding API keys with spend caps; hosting decision | ✋ Google spike: authorise → create sheet → append → read back → send email to self, recorded in `docs/evidence/google-spike.md` · ✋ keys work (one call each) · ✋ `git status` in D:\Mizan360 confirms the state |
| **1** | Thu 24 Dec | **Discovery session 1** notes · Repo skeleton (`backend/ frontend/ eval/ data/ docs/`), CLAUDE.md, ACTIVE_STATE.md, DECISIONS.md (ADRs from this design) · docker compose (Postgres 16 + pgvector) · FastAPI app, settings, structlog + masking · Alembic baseline: `orgs, users, sessions, audit_events, jobs, error_events` · login/logout/me, CSRF, 3 roles, permission dependency · job queue + worker loop · React shell + login page · CI (ruff, mypy, pytest with pgvector service, tsc, build, docker build, gitleaks) | Unauthenticated → 401; clerk on a manager route → 403; CSRF missing → 403 · wrong password ×N → rate limited · same job key twice → one row · expired lock → job reclaimed · transient error → retried with backoff, then `failed` at max · two worker threads never claim the same job · masking test: GSTIN/email/phone masked · `alembic upgrade head` from empty passes in CI · ✋ discovery notes committed **before** any product-feature commit |
| **2** | Fri 25 Dec | **Discovery session 2**: problem statement, agreed metric, scorecard, ✋ manual "before" timing · **Deploy skeleton** to the chosen host with login and pgvector · Synthetic generator v1: templates (split by family), Faker `en_IN`, valid/invalid GSTIN checksums, seeded discrepancies, scan degradation · 70 case sets + gold JSON + manifest; `SOURCES.md`, `CLEANING.md` | ✋ public URL login works from a phone · `/readyz` green on the host · `CREATE EXTENSION vector` succeeds on the host · generator is deterministic (same seed → same manifest hash) · gold files pass their own validators except deliberately seeded errors · manifest proves no template family in both splits · ✋ metric agreement recorded in writing |
| **3** | Sat 26 Dec | **Early end-to-end slice (digital PDFs):** upload (magic bytes, size/page caps, encrypted-PDF rejection), blobs, pages, sha256 dedupe · PyMuPDF text · **LLM selection spike** → ADR · chosen `LLMProvider` + `ReplayProvider` + `llm_calls` + price table + budget guard · extraction schema v1 (invoice, PO, GRN) + provenance check · minimal linking by exact PO number · first two engine rules written test-first in the final module (`QTY_VS_RECEIVED`, `PRICE_VARIANCE`) + `INCOMPLETE` for missing GRN · exception record · review screen with a recorded human decision · `eval/score.py` extraction suite · **baseline v1 saved** | ✋ demo: upload invoice + PO + GRN → fields extracted with page/evidence → three-way result → exception shown → reviewer records a decision (audited) · spoofed `.exe→.pdf` rejected; oversize rejected · identical file → same document · every LLM call writes an `llm_calls` row · budget guard blocks an over-cap call · replay tests run in CI offline · schema failure → one retry → `failed:schema` · quantity-over-received fixture → `MISMATCH`; missing GRN → `INCOMPLETE` · `eval/results/extraction/v1.json` with git sha, dataset hash, per-field scores |
| **4** | Sun 27 Dec | Tesseract OCR for scanned pages (slice extended to scans) · normalisers, validators, derived confidence, trust gate · correction API with optimistic lock + audit · vendor master + entity resolution (GSTIN, PAN, vendor code, `pg_trgm` suggestions) · PO/GRN/invoice persistence + document links · metric registry · chunker + **embedding selection spike** → ADR · chosen `EmbeddingProvider` + `embedding_calls` + indexing job · Document detail UI (page image, fields, evidence highlight, corrections) | Scanned fixture page gets OCR text · Hypothesis: amount parse/format round-trip; no float in outputs · ambiguous date flagged, not guessed · unverified critical field → document not trusted · correction keeps the original, writes audit, stale version → 409 · GSTIN match auto-links; name similarity never auto-links; cross-vendor PO → `VENDOR_PO_MISMATCH` · chunks never cross pages; metadata complete · re-index → zero new embedding calls |
| **5** | Mon 28 Dec | **Reconciliation engine** (test-first): snapshot loader, mode selection, line pairing, 9 rules, outcomes, explanations, immutable runs, replay, per-PO advisory lock, re-evaluation triggers, versioned `rule_configs` · reconciliation evals · Reconciliation list + Case workspace comparison view | ~25 named scenario tests green (exact, within tolerance, ±0.01 boundary, partial GRNs, cumulative over-billing, missing GRN → `INCOMPLETE`, currency, unit, cross-vendor, duplicate) · Hypothesis: line order doesn't change the outcome; tighter tolerance never turns MISMATCH into MATCHED · `replay(snapshot) == stored outcome` · concurrency test: two invoices on one PO line can't both pass · new GRN → `INCOMPLETE` becomes re-evaluated · `reconciliation_gold` = 50/50; `reconciliation_e2e` recorded |
| **6** | Tue 29 Dec | Cases + decisions incl. **proposed adjustment → human-entered amount** · approver ≠ corrector · Google OAuth (PKCE, `state`, encrypted token) · Sheets sync job (create sheet, key-column read, batched append, retries) · Integrations page · ✋ **first-slice demo to mentor** | Permission matrix table test passes · adjustment without amount/reason/basis → 422; amount > invoiced → 422; proposal alone can't sync · unapproved invoice can't sync (API + DB constraint) · fault injection: 429×2 → success; 429×6 → `failed`; response lost after append → no duplicate row · OAuth `state` mismatch → rejected · token stored encrypted · ✋ live: double sync → exactly one row (screenshot in `docs/evidence/`) · ✋ demo feedback logged |
| **7** | Wed 30 Dec | **Hybrid retrieval** (identifier + `tsvector` + pgvector + RRF + filters) · retrieval eval · **Investigation** (evidence pack, prompt, validator, insufficient-evidence path) · **Email** draft → edit → confirm (hash) → send, allow-list, `unknown` state · ✋ **mentor tries it live** | Retrieval eval table (lexical / vector / hybrid: Recall@5, MRR@10) recorded · vendor-A filter never returns vendor B; inactive policy never returned · validator flags a planted fake citation and an ungrounded number · starved case → `insufficient_evidence` · send without confirm → 409; stale hash → 409; non-allow-listed recipient → 403; CR/LF in subject → 422; timeout after send → `unknown`, no retry · ✋ one live email recorded · ✋ feedback logged in `docs/iteration-log.md` |
| **8** | Thu 31 Dec | **Ask Mizan** (built on Day 9 instead, ADR-034) · Vendor profile · Dashboard · Ops page (4 tables) · security review pass (separate reviewer agent) · **feature freeze at end of day** | Read-only role can't INSERT/UPDATE (test) · `statement_timeout` enforced · unknown tool or invalid params → clarification, nothing executed · "prime vendor" → clarify with metric options · same metric gives the same number on dashboard, vendor profile and Ask Mizan (consistency test) · ask_mizan eval recorded · Ops summary numbers equal direct SQL counts · security findings fixed or listed as limitations |
| **9** | Fri 1 Jan | Mentor-feedback change → **v2**; all eval suites re-run; v1→v2 report · ✋ **after-timing session** done by the owner → `docs/impact.md` · Playwright golden-path E2E in CI · backup + **restore test** · README fresh-clone timing · final deploy | `eval/REPORT.md` shows v1 vs v2 per suite with commit hashes · Playwright passes upload → correct → reconcile → investigate → email confirm → approve → sync (replay providers) · ✋ restore into a scratch DB succeeds · ✋ fresh clone running in < 10 min (timed) · ✋ raw before/after timings committed |
| **10** | Sat 2 Jan | Runbook, architecture diagram, known limitations, eval report, one-page case study, 2-minute video, discovery notes check, "mentor played the customer" note · mock interview rehearsal (12 questions) | ✋ Submission checklist with a link for each of the 8 items · ✋ every number in README/case study traces to an eval file or `impact.md` · ✋ resume line uses only measured numbers |

**Pre-agreed cut order** (applied only if a day's acceptance tests aren't met by its end; each cut recorded in `ACTIVE_STATE.md` and the limitations list):
1. Ask Mizan: 12 tools → 7 tools (done, ADR-034).
2. Dashboard reduced to counts; vendor profile tabs reduced to overview + documents + discrepancies.
3. Playwright E2E reduced to the reconcile → approve → sync segment.
4. Optional Sheets vendor-master import dropped.
5. Diversity cap and nDCG dropped from retrieval reporting (Recall@5 and MRR stay).

**Never cut:** provenance, trust gate, two/three-way engine and its tests, proposal-only adjustments, approval gate, Sheets idempotency, email confirmation, pgvector hybrid retrieval and its eval, extraction eval v1/v2, LLM/embedding call logging, PII masking, deployment, CI.

---

## 9. Open decisions and external dependencies

### 9.1 Decisions for you

| # | Decision | Options | Recommendation | Needed by |
|---|---|---|---|---|
| O1 | Host | **Decided (24 Dec):** AWS EC2, Mumbai (ADR-029) | — | — |
| O2 | Default meaning of "purchase value" | Approved invoice totals vs PO commitments | Approved invoice totals | Day 4 |
| O3 | Sheets vendor-master import tab | Yes / no | Yes if Day 6 is on time | Day 6 |
| O4 | Roles | clerk / manager / admin | Accept | Day 1 |
| O5 | Candidates for the spikes | LLM: two Anthropic models (F12); embeddings: 2–3 models | Accept; decide from spike data | Day 3 / 4 |

### 9.2 Requirements that depend on the mentor

| Requirement | What the mentor must provide or confirm | Blocks |
|---|---|---|
| R1 Discovery | **Changed:** team authors the brief with mentor permission. Two documented sessions still required (the project owner role-plays the AP Executive; Claude interviews) | Discovery points |
| Program clock | **Resolved:** deadline 2 Jan 2027; gates flexible if complete on time | — |
| Scorecard framing | Acceptance of "one workflow: exception → resolution" for the "Fits 3 weeks" criterion | Scorecard ≥ 12 |
| R2 Data | The mentor asked for synthetic data generated from real invoice layouts; ours are our own designs. On 26 Dec 2026 the mentor saw the D04 set and the D10 invoice, with our question whether self-designed layouts count as realistic, and replied "these are good" (reported by the owner). Optional: 5–10 authorised-anonymised samples | — |
| R3 Integration | That a Mizan-created sheet (`drive.file`) + Gmail via OAuth counts as "a system the user already uses"; if not, Google Picker (option 2) | Integration points |
| Financial rules | Tolerances, rounding convention, non-PO invoice policy, adjustment / credit-note policy | Defaults stay labelled "demo assumption" until confirmed |
| R9 Iteration | A live trial and feedback (Day 7) | v2 eval |
| R10 Impact | Before (Day 2) and after (Day 9) timing sessions acting as the user | Impact points |
| Submission | "Mentor played the customer" note | Submission pack |

### 9.3 Requirements that depend on external accounts

| Dependency | Used for | Owner | Needed by |
|---|---|---|---|
| ≥ 17 GB free disk on your PC | Local Docker; lets me work in D:\Mizan360 directly | You | Day 0 |
| GitHub public repo (+ Actions, secret scanning / push protection on) | Repo, CI, GHCR | You | Day 1 |
| Google Cloud project + OAuth consent (Testing, External) + personal test Gmail | Sheets, Gmail | You (I'll guide) | Day 0 spike; Day 6 build |
| LLM API key (Anthropic), spend-capped ~$5 | Comparing the two models, then the app | You | Day 3 |
| Embedding API key(s) for the candidates | Embedding spike, then one provider | You | Day 4 |
| AWS account with budgets/alerts set | Deployment | You | Day 2 |
| Domain or IP-based hostname | HTTPS via Caddy | You | Day 2 |

### 9.4 Facts to verify on the day **[V]**
Current LLM and embedding prices and model names (Day 3–4) · pgvector availability on the chosen host (Day 2) · reduced-dimension embedding support for the chosen model (Day 4) · Google behaviour per the F11 checklist (Day 0).
