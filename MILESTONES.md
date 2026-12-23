# Milestones

> **Start of every work session:** read `ACTIVE_STATE.md` (where we are) → this file (what today must deliver) → the relevant section of `docs/ARCHITECTURE.md` §8 (full acceptance tests).
> **End of every session:** tick what passed, link the evidence, update `ACTIVE_STATE.md`, commit.
> A milestone is **done** only when its acceptance checks pass; code existing isn't enough.

**Deadline:** 2 Jan 2027 · **Feature freeze:** end of Day 8

| Day | Date | Milestone (what you can show afterwards) | Key acceptance checks | Status | Evidence |
|---|---|---|---|---|---|
| 0 | 23 Dec | Design approved; brief, discovery script, edge cases in repo; accounts ready | First commit pushed; Google spike works; API keys work | 🟡 In progress | First commit pushed: `9d206f5`; ADRs, `docs/discovery/` |
| 1 | 24 Dec | **Discovery 1 done; Discovery 2A (metric agreed) before any code.** Skeleton runs: login with roles, job queue, CI green | 401/403 tests; job retry/recovery tests; masking test; CI green | 🟡 In progress | Session 1 notes: `docs/discovery/session-1-2026-12-23.md` |
| 2 | 25 Dec | **Discovery 2B (walkthrough + "before" timing).** App live on public URL; 70-case synthetic dataset | Login works from a phone; pgvector on host; generator reproducible; no dev/eval leakage | ⬜ | |
| 3 | 26 Dec | **First full flow (digital PDFs):** upload → extract → three-way match → exception → human review. Baseline eval v1 | Demo works end to end; MISMATCH / INCOMPLETE fixtures pass; `eval/results/extraction/v1.json` | ⬜ | |
| 4 | 27 Dec | Scans (OCR), corrections with audit, vendor linking, document indexing (embeddings) | Trust gate; name-only never auto-links; chunks keep page metadata | ⬜ | |
| 5 | 28 Dec | Full two-way/three-way engine with explanations and replay | ~25 scenario tests; replay = stored; concurrency test; gold eval 50/50 | ⬜ | |
| 6 | 29 Dec | Approvals (proposal-only adjustments) + Google OAuth + Sheets sync. **Demo to mentor** | Unapproved can't sync; double sync → one row; 429 retry tests | ⬜ | |
| 7 | 30 Dec | Hybrid RAG investigation with citations + confirmed Gmail email. **Mentor live trial** | Retrieval eval table; fake citation caught; no send without confirm | ⬜ | |
| 8 | 31 Dec | Ask Mizan, vendor profiles, dashboard, Ops page. **Feature freeze** | Read-only role; clarification on vague metrics; same number everywhere | ⬜ | |
| 9 | 1 Jan | v2 eval after feedback; after-timing (impact); E2E test; restore test | v1 vs v2 report; raw timings; fresh clone < 10 min | ⬜ | |
| 10 | 2 Jan | Submission pack: video, case study, runbook, limitations, eval report | Every number traceable; checklist complete | ⬜ | |

Legend: ⬜ not started · 🟡 in progress · ✅ done (evidence linked) · 🔴 blocked

**If a day slips:** apply the cut order in `docs/ARCHITECTURE.md` §8, record the cut here and in `ACTIVE_STATE.md`.
