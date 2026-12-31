# FDE Compliance Tracker

> Status values: **Not started · In progress · Done (evidence linked) · Blocked · Mentor confirmation needed.**
> Rule: nothing is "Done" without a link to evidence in this repo.

**Updated:** 2026-12-26

## Mandatory requirements

| # | Requirement | Evidence required | Status | Evidence / notes |
|---|---|---|---|---|
| R1 | Discovery: ≥2 sessions, problem statement, agreed metric before building | `docs/discovery/session-1-*.md`, `session-2-*.md`, problem statement, metric agreement, mentor permission for a team-authored brief | Done — Sessions 1 and 2A held; problem statement and metric agreed before any code (docs/discovery/session-2a-2026-12-23.md). Mentor permitted a team-authored brief (reported by the owner, 23 Dec 2026). Separate approval of the brief text was not requested. | Sessions: `docs/discovery/session-1-2026-12-23.md`, `session-2a-2026-12-23.md`; problem statement + metric agreed before any code (2A); summary `docs/discovery/discovery-summary.md` |
| R2 | ≥50 realistic/anonymised examples; cleaning documented | `data/SOURCES.md`, `data/CLEANING.md`, `eval/datasets/*/manifest.json` | In progress | 70 synthetic case sets (20 dev, 50 eval): `eval/datasets/ap_cases/manifest.json`; `data/SOURCES.md`, `data/CLEANING.md`. Scans and photos are added on Day 4. The mentor asked for data "generated from real invoice layouts"; ours are our own designs from standard GST invoice fields. On 26 Dec 2026 the mentor saw the D04 set and the D10 invoice, with our question whether self-designed layouts count as realistic, and replied "these are good" (reported by the owner) |
| R3 | Integration with auth, retries, error handling | Google spike evidence, integration tests, live sync/send evidence | Not started | ADR-007 |
| R4 | AI component with structured (JSON schema) output | Extraction schema, validation tests | Not started | — |
| R5 | 50+ labelled cases, scoring script, ≥2 versions | `eval/score.py`, `eval/results/*/v1.json`, `v2.json`, `eval/REPORT.md` | Not started | — |
| R6 | Guardrails: approval before external actions, low-confidence flags, PII masking | Tests for approval gate, trust gate, masking | Not started | — |
| R7 | Public URL with login, Docker, CI on every push | Live URL, Dockerfile, Actions runs | In progress: login, Docker, CI and the public URL are live | https://mizan.abansal.dev, `Dockerfile`, `docker/smoke-test.sh`, `.github/workflows/ci.yml` |
| R8 | LLM calls logged (latency, tokens, cost); visible error count | `llm_calls` table, the Health page | Built on `day-8-dashboard`, not merged | `backend/tests/test_ops.py`, `frontend/src/pages/Health.test.tsx` |
| R9 | Feedback loop logged with before/after | `docs/iteration-log.md`, eval diff | Not started | — |
| R10 | Before/after metric measured with user; README, runbook, diagram, limitations | `docs/impact/`, README, `docs/RUNBOOK.md`, diagram, limitations | Not started | — |

## Submission pack

| Item | Status |
|---|---|
| Public repo with real commit history; README runs locally in < 10 min | Not started |
| Live URL with demo login | Live since 25 Dec: https://mizan.abansal.dev |
| 2-minute demo video | Not started |
| One-page case study | Not started |
| Discovery notes from every session (names removed) | Not started |
| Eval report | Not started |
| Architecture diagram | In progress (in `docs/ARCHITECTURE.md`) |
| Runbook and known limitations | Not started |
| "Mentor played / approved simulated customer" note | Not started |

## Automatic-rejection checks (verify before submission)

| Check | Status |
|---|---|
| No invented or unmeasured numbers (every number traced to eval files or `docs/impact/`) | Ongoing |
| Eval set exists | Not started |
| Not localhost-only | Not started |
| Owner can explain every file | Ongoing (PR notes, ADRs) |
| "Forward Deployed Engineer" never used as a job title | Ongoing |
| No real personal/financial data in repo (`.gitignore`, gitleaks in CI) | `.gitignore` in place; CI pending |
