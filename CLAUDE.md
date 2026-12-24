# CLAUDE.md — working rules for AI assistance on Mizan 360

**Product:** AP exception platform. Documents (invoice, PO, GRN) → extraction with provenance → deterministic two-way/three-way reconciliation → exception investigation (hybrid RAG) → human decision → Google Sheets sync and Gmail vendor email.
**Start every session by reading:** `ACTIVE_STATE.md` → `MILESTONES.md` → the relevant part of `docs/ARCHITECTURE.md`. End every session by updating `ACTIVE_STATE.md` and ticking `MILESTONES.md`.
**Source of truth (in this order; the first ones win where they differ):** `docs/PRODUCT_REQUIREMENTS.md` (scope + acceptance) → `docs/RECONCILIATION_POLICY.md` (rules) → `docs/SHEETS_SYNC.md` (sync) → `docs/DATA_MODEL.md` (tables) → `MILESTONES.md` (plan) → `docs/ARCHITECTURE.md` and `DECISIONS.md`. Current status: `ACTIVE_STATE.md`. Do not change architecture without an ADR discussed with the owner.

## Hard rules
1. Money and quantities are `Decimal` / `NUMERIC`. No float in any money path.
2. No arithmetic, matching, approval or amount decisions in prompts or LLM output.
3. Never invent values, metrics, eval results, discovery content or deployment status.
4. All outbound calls go through the shared call wrapper (timeout, retry classification, logging).
5. Never log document text or unmasked GSTIN/PAN/email/phone.
6. No secrets in code or commits; config only via environment (`.env`, placeholders in `.env.example`). Nothing from `data/private/` is ever committed.
7. No external side effect (Sheets write, email send) without a recorded human decision / explicit confirmation.
8. Ask before adding a dependency or a new service.
9. Every new behaviour gets a meaningful test; financial rules are written test-first.
10. Ask Mizan never executes model-generated SQL.
11. Commits: use the owner's git identity; plain Conventional Commit messages with no AI attribution trailers. Never `git push --force` or rewrite history without the owner's approval.
12. Never read or print `.env` or anything in `data/private/` (also denied in `.claude/settings.json`).
13. Commit cadence: one commit per complete, working unit (tests passing). Batch small doc fixes into one commit; no commits for half-done work.
14. TDD for all backend logic: write a failing test first, make it pass with the smallest change, then refactor. Mention the failing test in the commit/PR notes.

## Commands (added as the code lands)
No `make`. Database, from the repo root: `docker compose up -d --wait db` (Postgres on port 5433).
Backend, from `backend/`:
- Migrate: `uv run alembic upgrade head` · Demo users: `uv run python -m mizan.seed` · Run the API: `uv run uvicorn --factory mizan.main:create_app --reload` · Run the worker: `uv run python -m mizan.worker`
- Test: `uv run pytest` · Lint and types: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`
- After changing a route or its models: `uv run python -m mizan.openapi`, then `npm run types` in `frontend/`

Frontend, from `frontend/` (Node 24.15+): `npm ci` · Dev server (needs the API running): `npm run dev` · Checks: `npm run lint`, `npm test`, `npm run build`
Whole app in Docker, from the repo root: `docker compose up -d --build --wait api worker` · Demo users: `docker compose run --rm seed` · Image and stack test: `bash docker/smoke-test.sh`

Eval and reset-demo commands are added here when they exist.

## Definition of done
Acceptance tests for the task pass · CI green · `ACTIVE_STATE.md` updated · evals run if extraction/retrieval changed · PR description contains a 3-line "what this code does" note so the owner can explain it.

## Out of scope unless an ADR says otherwise
Multi-tenancy/RLS, SSO, S3/SQS/Redis/Celery, separate vector DB, LangChain/LlamaIndex, agent frameworks, payments/ERP writes, credit-note workflows, currency/unit conversion.
