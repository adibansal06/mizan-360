# Active State

> Hand-off note for the next work session. Update at the end of every session.

**Updated:** 2026-12-24 · **Day:** 1 (foundation built: 4 of 4 commits on branch `day-1-foundation`, PR not opened yet) · **Deadline:** 2 Jan 2027
**Design baseline:** Technical Design v0.4.1 (approved), `docs/ARCHITECTURE.md`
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
- **Day 1, commit 4 of 4 (frontend shell, image, CI):** login page, app shell and logout; API types generated from `frontend/openapi.json`, with our real error format declared. One image runs the api, worker and migrations; `docker-compose.yml` runs the whole app. `docker/smoke-test.sh` checks the image and worker restarts, locally and in CI.

## Next (in order)
1. Owner: review and merge the Day 1 PR on GitHub (not opened yet).
2. Owner + Claude: **Discovery Session 2B** on Day 2: walkthrough + "before" timing (Set A) with synthetic documents.
3. Owner: Day 0 accounts: Google Cloud project per ARCHITECTURE F11 checklist (add Google Picker API key), spend-capped API keys, hosting choice.
4. Day 2 deployment: configure uvicorn proxy headers with the trusted proxy IPs on the host (`--proxy-headers`, `--forwarded-allow-ips`). Without this every visitor appears to share one IP, and 20 failed logins would block everyone. Trust only the host's proxy, or callers could fake their IP.
5. Check free disk space before Day 2–3 (local Docker); not urgent.

## Blockers / waiting on
- Hosting decision (O1): Render vs EC2.

## Open decisions
| ID | Decision | Status |
|---|---|---|
| O1 | Host | Open |
| O2 | Default meaning of "purchase value" | Proposed: approved invoice totals |
| O3 | Sheets vendor-master import | Decide Day 6 |
| O4 | Existing tracker access | **Decided:** Google Picker + `drive.file` (ADR-015) |
| O5 | Exception ownership | **Decided:** in MVP (ADR-016) |
| O6 | Revised invoices / credit notes | **Decided:** supersession linking (ADR-017); credit notes → PRD §6 Q10 |
| Q1–Q11 | Scope and business-rule questions | **Decided** · `docs/PRODUCT_REQUIREMENTS.md` §7 |
| — | Policies | **Confirmed (simulated)** in Session 2A → `docs/RECONCILIATION_POLICY.md` |

## Latest eval results
None yet. Baseline v1 is due Day 3.
