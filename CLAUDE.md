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
15. Client isolation: every new client-owned table gets `org_id`, row-level security and links that include `org_id`, in the same migration (`docs/DATA_MODEL.md`). Never work around it with the owner database role.
16. Every new endpoint is part of the public API: documented, in the route × caller test, tested for client isolation, and never used by the frontend through a private shortcut.
17. A feature isn't done until its rows in the graceful degradation table (`docs/PRODUCT_REQUIREMENTS.md` §3b) work, are tested and are visible in the UI.

## Commands (added as the code lands)
No `make`. Database, from the repo root: `docker compose up -d --wait db` (Postgres on port 5433).
Backend, from `backend/`:
- Migrate: `uv run alembic upgrade head` · Demo users: `uv run python -m mizan.seed` · Run the API: `uv run uvicorn --factory mizan.main:create_app --reload` · Run the worker: `uv run python -m mizan.worker`
- Test: `uv run pytest` · A new test file also goes into one group of `tests/ci_groups.py`: CI runs the three groups at the same time · Lint and types: `uv run ruff check . ../data/generators ../eval`, `uv run ruff format --check . ../data/generators ../eval`, `uv run mypy`
- Documents to click through without an AI key: `uv run python -m tests.local_data`, with the worker running. The readings are made up, never an AI result. Two of the cases (X01, X02) aren't in the dataset
- Load the policy documents for the search, with the worker running: `uv run python -m mizan.policies`
- After changing a route or its models: `uv run python -m mizan.openapi`, then `npm run types` in `frontend/`

Test dataset, from `data/`: `uv run --project ../backend python -m generators` rewrites all of `eval/datasets/ap_cases/`, the PDFs in `eval/datasets/timing/`, and the PDFs and `manifest.json` in `eval/datasets/policies/`. Never edit those files by hand; `eval/datasets/policies/questions.json` is written by hand. The timing answers (`eval/datasets/timing/answers.json`) are written by hand; never tell the owner what is in them, or which timing folder has which problem, before both timing sessions are done. Practice scans S01–S08: `python -m generators.scans`. Coverage of the edge cases: `uv run --project ../backend python -m generators.coverage`

Frontend, from `frontend/` (Node 24.15+): `npm ci` · Dev server (needs the API running): `npm run dev` · Checks: `npm run lint`, `npm test`, `npm run build`
Whole app in Docker, from the repo root: `docker compose up -d --build --wait api worker` · Demo users: `docker compose run --rm seed` · Image and stack test: `bash docker/smoke-test.sh` · Production files: `bash docker/smoke-test-prod.sh`

Eval, from the repo root: `uv run --project backend python -m eval run --suite extraction --split dev --tag NAME [--model …] [--cases D01-D10]`. It calls the real AI and stops at `--max-cost` (default $1). `--estimate` prints the highest cost and stops; `--replay` uses the answers stored under that tag. Never run `--split eval` to try something out. Policy search: `uv run --project backend python -m eval run --suite retrieval --split dev --replay`; without `--replay`, only texts that aren't stored yet are sent. Investigation: `uv run --project backend python -m eval run --suite investigation --split dev --prompt v2 --replay`; `--split final` was asked once and is only replayed. It needs a migrated database. Vendor email: the same with `--suite email_draft --prompt v1`; at most 40 real calls in all, and `--split final` was asked once. After changing a fixed question to the policies: the same command with `--embed-questions`, and nothing else. Ask Mizan: `uv run --project backend python -m eval run --suite ask --split dev --prompt v2 --replay`; at most 250 real calls in all, and `--split final` was asked once. Its questions and answers (`eval/datasets/ask/`) are written by hand.

The reset-demo command is added here when it exists.

## Definition of done
Acceptance tests for the task pass · CI green · `ACTIVE_STATE.md` updated · evals run if extraction/retrieval changed · PR description contains a 3-line "what this code does" note so the owner can explain it.

## Out of scope unless an ADR says otherwise
Client self-sign-up and billing, SSO, S3/SQS/Redis/Celery, separate vector DB, LangChain/LlamaIndex, agent frameworks, payments/ERP writes, credit-note workflows, currency/unit conversion.
