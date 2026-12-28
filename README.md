# Mizan 360

**Financial exception intelligence for Accounts Payable**: an FDE-style project (simulated customer engagement).

> **Live:** https://mizan.abansal.dev (login page; first deployed on 25 December 2026)
>
> **Status: Day 2, foundation in progress.** The backend base (settings, masked logging, error handling, health checks), login with roles, the job queue and worker, a frontend shell with a login page, and the Docker image exist. There are no product features yet. Nothing in this README claims a working feature until it is implemented and tested.

## What it will do
Turn supplier invoices, purchase orders and goods-receipt notes into linked, verified records. Run deterministic two-way/three-way matching. Investigate exceptions with cited evidence. Let a human decide. Then record approved outcomes in Google Sheets and send confirmed vendor emails via Gmail.

## Repository map
| Path | Contents |
|---|---|
| `backend/` | FastAPI app, migrations and tests |
| `frontend/` | React app; its API types are generated from `openapi.json` |
| `Dockerfile`, `docker-compose.yml`, `docker/` | One image for the api, worker and migrations; the local stack; the smoke tests |
| `docker-compose.prod.yml`, `docs/RUNBOOK.md` | The public server, used on top of `docker-compose.yml`, and how to run it. Live at https://mizan.abansal.dev |
| `docs/ARCHITECTURE.md` | Technical Design v0.4.1 (approved baseline) |
| `DECISIONS.md` | Architecture decision records |
| `ACTIVE_STATE.md` | Current status, next steps, blockers |
| `MILESTONES.md` | Day-by-day milestones with acceptance checks and status |
| `docs/COMPLIANCE.md` | FDE requirement tracker with evidence links |
| `docs/discovery/` | Customer brief (simulated), discovery script, session notes |
| `docs/edge-cases.md` | Edge cases → rules → expected outcomes |
| `data/` | Source register; generators (later); `data/private/` is git-ignored |
| `CLAUDE.md` | Rules for AI-assisted development |

## Run the whole app
Needs only [Docker Desktop](https://www.docker.com/products/docker-desktop/). From the repo root:
```
cp .env.example .env
docker compose up -d --build --wait api worker
docker compose run --rm seed
```
Then open http://127.0.0.1:8000 and log in as `clerk`, `manager`, `manager2` (a second Finance Manager, who can approve what the first one corrected) or `admin` with the `DEMO_PASSWORD` from your `.env`. `riverbend` is a manager at a second fictional client, with the same password; neither client can see the other's data.

## Development setup
Needs Docker Desktop, Node 24.15+ and [uv](https://docs.astral.sh/uv/) (which installs Python 3.12 for you).

From the repo root:
```
cp .env.example .env
docker compose up -d --wait db
cd backend
uv run alembic upgrade head
uv run python -m mizan.seed
uv run uvicorn --factory mizan.main:create_app --reload
```
Then open http://127.0.0.1:8000/readyz. It should say `"status":"ready"`.

For the frontend, in a second terminal, from `frontend/`: `npm ci`, then `npm run dev`, and open http://localhost:5173. Stop the Docker `api` first if it is running, because both use port 8000.

Checks, from `backend/` (the tests use their own `mizan_test` database):
```
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
```
From `frontend/`: `npm run lint`, `npm test` and `npm run build`. From the repo root: `bash docker/smoke-test.sh`, which builds the image and tests the stack without touching your `.env` or development database. `bash docker/smoke-test-prod.sh` does the same for the production files.

## Data and privacy
All demo and evaluation documents are **synthetic** unless `data/SOURCES.md` records otherwise. Real documents are used only with explicit permission, anonymised, and never committed. Secrets live only in `.env` (see `.env.example`).
