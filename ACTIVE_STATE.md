# Active State

> Hand-off note for the next work session. Update at the end of every session.

**Updated:** 2026-12-23 · **Day:** 0 (pre-implementation) · **Deadline:** 2 Jan 2027
**Design baseline:** Technical Design v0.4.1 (approved), `docs/ARCHITECTURE.md`
**Repo:** https://github.com/adibansal06/mizan-360.git (branch `main`)

## Done
- Technical design approved (v0.4.1) with owner conditions recorded.
- Day 0–1 documents drafted: customer brief, discovery script, edge-case catalogue, decision records, compliance tracker, repo hygiene files (`.gitignore`, `.env.example`, `.gitattributes`).
- Repo initialised and first commit pushed to `main` (`9d206f5`); `.claude/settings.json` added.
- **Discovery Session 1 done** (23 Dec): [`docs/discovery/session-1-2026-12-23.md`](docs/discovery/session-1-2026-12-23.md). Show-don't-tell walkthrough not done; moved to Session 2B.

## Next (in order)
1. Owner: send the customer brief to the mentor for approval; paste the reply into the brief.
2. Owner + Claude: **Discovery Session 2A** on 24 or 25 Dec, afternoon, **before any Day 1 code**: problem statement, agreed metric, hold rules/tolerances, decisions (O4–O6 below), scorecard. Use `docs/discovery/discovery-script.md`; notes within 24 h. Simulated session: the project owner role-plays the AP Executive (using customer-brief.md as the role card); Claude interviews. Answers come only from the owner; nothing is invented. Before/after timing is done by the owner; this is stated as a limitation.
3. Claude: Day 1 code foundation (skeleton, auth, job queue, CI) — starts **only after the Session 2A notes are committed**.
4. Owner + Claude: **Discovery Session 2B** on Day 2: walkthrough + "before" timing with synthetic documents.
5. Check free disk space before Day 2–3 (needed for local Docker); not urgent.
6. Owner: Day 0 accounts: Google Cloud project per ARCHITECTURE F11 checklist, spend-capped API keys, hosting choice.

## Blockers / waiting on
- Mentor approval of the customer brief.
- Session 2A notes (blocks Day 1 code).
- Hosting decision (O1): Render vs EC2.

## Open decisions
| ID | Decision | Status |
|---|---|---|
| O1 | Host | Open |
| O2 | Default meaning of "purchase value" | Proposed: approved invoice totals |
| O3 | Sheets vendor-master import | Decide Day 6 |
| O4 | Google Sheets access to the customer's existing tracker: Google Picker (keeps `drive.file`) or the broader `spreadsheets` scope | Open · owner: Aditya · decide in Session 2A |
| O5 | Exception ownership and follow-up fields per case (assignee, awaiting response from, last follow-up date, status history) | Open · owner: Aditya · decide in Session 2A |
| O6 | Revised invoices and credit notes: link a revised invoice to the one it replaces; how to handle credit notes | Open · owner: Aditya · decide in Session 2A |
| — | Policies in brief §9 | Demo assumptions until Session 2A |

## Latest eval results
None yet. Baseline v1 is due Day 3.
