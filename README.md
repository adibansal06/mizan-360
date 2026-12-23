# Mizan 360

**Financial exception intelligence for Accounts Payable**: an FDE-style project (simulated customer engagement).

> **Status: Day 1, foundation in progress.** The backend base (settings, masked logging, error handling, health checks) and login with roles exist. There are no product features yet. Nothing in this README claims a working feature until it is implemented and tested.

## What it will do
Turn supplier invoices, purchase orders and goods-receipt notes into linked, verified records. Run deterministic two-way/three-way matching. Investigate exceptions with cited evidence. Let a human decide. Then record approved outcomes in Google Sheets and send confirmed vendor emails via Gmail.

## Repository map
| Path | Contents |
|---|---|
| `backend/` | FastAPI app, migrations and tests |
| `docker-compose.yml`, `docker/` | Local Postgres 16 with pgvector |
| `docs/ARCHITECTURE.md` | Technical Design v0.4.1 (approved baseline) |
| `DECISIONS.md` | Architecture decision records |
| `ACTIVE_STATE.md` | Current status, next steps, blockers |
| `MILESTONES.md` | Day-by-day milestones with acceptance checks and status |
| `docs/COMPLIANCE.md` | FDE requirement tracker with evidence links |
| `docs/discovery/` | Customer brief (simulated), discovery script, session notes |
| `docs/edge-cases.md` | Edge cases → rules → expected outcomes |
| `data/` | Source register; generators (later); `data/private/` is git-ignored |
| `CLAUDE.md` | Rules for AI-assisted development |

## Local setup
Needs [Docker Desktop](https://www.docker.com/products/docker-desktop/) and [uv](https://docs.astral.sh/uv/) (which installs Python 3.12 for you).

From the repo root:
```
cp .env.example .env
docker compose up -d --wait db
cd backend
uv run alembic upgrade head
uv run python -m mizan.seed
uv run uvicorn --factory mizan.main:create_app --reload
```
Then open http://127.0.0.1:8000/readyz. It should say `"status":"ready"`. The seed step creates the demo users `clerk`, `manager` and `admin`, all with the `DEMO_PASSWORD` from your `.env`.

Checks, from `backend/` (the tests use their own `mizan_test` database):
```
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
```

## Data and privacy
All demo and evaluation documents are **synthetic** unless `data/SOURCES.md` records otherwise. Real documents are used only with explicit permission, anonymised, and never committed. Secrets live only in `.env` (see `.env.example`).
