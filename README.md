# Mizan 360

**Financial exception intelligence for Accounts Payable**: an FDE-style project (simulated customer engagement).

> **Status: pre-implementation (Day 0).** No application code exists yet. This repository currently holds the approved technical design, discovery materials and the data plan. Nothing in this README claims a working feature until it is implemented and tested.

## What it will do
Turn supplier invoices, purchase orders and goods-receipt notes into linked, verified records. Run deterministic two-way/three-way matching. Investigate exceptions with cited evidence. Let a human decide. Then record approved outcomes in Google Sheets and send confirmed vendor emails via Gmail.

## Repository map
| Path | Contents |
|---|---|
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
Added on Day 1 with the code skeleton (target: running locally in under 10 minutes).

## Data and privacy
All demo and evaluation documents are **synthetic** unless `data/SOURCES.md` records otherwise. Real documents are used only with explicit permission, anonymised, and never committed. Secrets live only in `.env` (see `.env.example`).
