# Architecture Decision Records

Format: **Context · Decision · Alternatives · Consequences.** Full reasoning is in `docs/ARCHITECTURE.md` (Technical Design v0.4.1). Status values: Accepted · Superseded · Proposed.

---

### ADR-001 · Modular monolith: one image, `api` + `worker` processes — Accepted (23 Dec 2026)
- **Context:** one developer, 10 days; long-running document and AI work must not block requests.
- **Decision:** one FastAPI codebase with internal modules; the same Docker image runs an API process and a worker process.
- **Alternatives:** microservices (operational overhead, no benefit at this scale); a single process with background tasks (work lost on restart).
- **Consequences:** simple deployment and debugging; module boundaries enforced by code structure, not the network.

### ADR-002 · Minimal PostgreSQL job queue — Accepted
- **Context:** need retries, idempotency and crash recovery without a broker.
- **Decision:** one `jobs` table; claim with `FOR UPDATE SKIP LOCKED`; a job whose lock has expired is claimable again; exponential backoff; terminal `failed`; unique idempotency key; follow-up jobs enqueued in the same transaction as results.
- **Alternatives:** SQS + outbox, Celery + Redis, Procrastinate, FastAPI BackgroundTasks.
- **Consequences:** about 100 lines, transactional with business data; no priorities or scheduler. At-least-once processing, so handlers must be idempotent.

### ADR-003 · PostgreSQL + pgvector hybrid retrieval — Accepted
- **Context:** investigation needs semantic retrieval over policies and documents plus exact identifier lookup.
- **Decision:** structure-aware, page-bounded chunks; embeddings behind an adapter at a fixed 768 dimensions; three paths (identifier, `tsvector`, pgvector cosine) fused with RRF; filters in SQL; exact scan before any ANN index.
- **Alternatives:** keyword-only, vector-only, Pinecone/Chroma, LangChain/LlamaIndex.
- **Consequences:** one database; retrieval eval (lexical vs vector vs hybrid) justifies the choice with numbers.

### ADR-004 · Deterministic reconciliation as a pure function — Accepted
- **Context:** financial outcomes must be correct, explainable and reproducible.
- **Decision:** `reconcile(snapshot, config)` with no DB or clock inside; `Decimal` money; versioned immutable rule configs; mode chosen per PO line (goods → three-way, services → two-way); missing GRN → `INCOMPLETE`; cumulative quantities; per-PO advisory lock; immutable, replayable runs.
- **Alternatives:** LLM-judged matching (rejected); a rules engine library (unnecessary).
- **Consequences:** exhaustive unit and property tests; historical results replayable from stored snapshots.

### ADR-005 · LLM extraction with field-level provenance and Tesseract text layer — Accepted
- **Context:** documents vary in layout; values must be traceable and never invented.
- **Decision:** schema-validated LLM extraction (amounts as strings → `Decimal` in code), each field with page + evidence quote; evidence verified against the PyMuPDF/Tesseract text layer; confidence derived from verification and validators, never self-reported; critical fields must be trusted before reconciliation.
- **Alternatives:** template/regex extraction; Textract/Azure document AI; OCR-only.
- **Consequences:** Tesseract adds ~30 MB and CPU per scanned page; poor scans go to human review.

### ADR-006 · One LLM and one embedding provider behind adapters; chosen by spike — Accepted
- **Context:** provider not yet chosen; avoid building three integrations.
- **Decision:** `LLMProvider` and `EmbeddingProvider` protocols; one production implementation each, chosen after a throwaway spike measuring accuracy, cost and latency on dev data; replay/fake doubles for tests.
- **Consequences:** switching later = one class + tests. Spike results recorded as ADR-006a / ADR-006b.

### ADR-007 · Google OAuth with `drive.file` + `gmail.send`, Testing mode — Accepted (pending Day 0 verification)
- **Context:** need an authenticated integration with systems the customer uses.
- **Decision:** authorization-code flow with PKCE; Mizan creates the AP Register sheet (`drive.file`, non-sensitive); Gmail send-only scope; encrypted refresh token; personal test Gmail account.
- **Alternatives:** service account (no personal Gmail sending, key-file risk); `spreadsheets` scope (broader than needed); Google Picker (stretch).
- **Consequences:** 7-day refresh-token expiry in Testing mode, so a re-connect step goes in the runbook; existing-sheet access needs the Picker.

### ADR-008 · Local session authentication with three roles — Accepted
- **Decision:** argon2id passwords, server-side sessions in httpOnly cookies, CSRF token, login rate limiting; roles clerk / manager / admin; a permission matrix enforced server-side and tested per endpoint.
- **Alternatives:** Cognito/Auth0/OIDC (not required; costs setup time).

### ADR-009 · Adjustments are proposals; humans set approved amounts — Accepted
- **Decision:** the engine shows a labelled proposed adjustment; a manager enters the amount, reason code and basis; validation and audit; the proposal can never be synced as a payable amount.
- **Consequences:** payable policy (short-pay vs credit note) stays a customer decision.

### ADR-010 · Ask Mizan uses a validated, read-only query catalogue — Accepted
- **Decision:** the LLM selects a tool and parameters only; Pydantic validation; hand-written read-only functions over reporting views; read-only DB role, statement timeout, row limit; clarification for ambiguous metrics. No model-generated SQL is ever executed.

### ADR-011 · Synthetic data with explicit provenance tiers — Accepted
- **Decision:** 70 synthetic case sets (20 dev / 50 eval, split by layout family) generated from layouts modelled on real-world formats; tiers `synthetic` / `public-real` / `authorised-anonymised`; results reported per tier; real documents only with permission, in git-ignored `data/private/`.

### ADR-012 · Original files stored in PostgreSQL behind a `BlobStore` interface — Accepted
- **Consequences:** fine for hundreds of documents; moving to S3/R2 is a configuration change.

### ADR-013 · Simulated customer brief authored by the team, mentor-approved — Accepted
- **Context:** mentor permitted the team to author the brief through discussion.
- **Decision:** brief in `docs/discovery/customer-brief.md`; two documented sessions, labelled "simulated customer engagement" everywhere. Simulated session: the project owner role-plays the AP Executive (using customer-brief.md as the role card); Claude interviews. Answers come only from the owner; nothing is invented. Before/after timing is done by the owner; this is stated as a limitation.

### ADR-014 · Early end-to-end slice on Day 3 — Accepted
- **Decision:** by Day 3, one complete flow on digital PDFs: upload → extraction → three-way matching (first two rules, written in the final module) → exception → human review decision. Later days extend it instead of replacing it.
