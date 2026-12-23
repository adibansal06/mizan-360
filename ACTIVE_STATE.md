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
- **Discovery Session 2A done** (23 Dec, before any code): [`docs/discovery/session-2a-2026-12-23.md`](docs/discovery/session-2a-2026-12-23.md). Problem statement and metric agreed; hold rules confirmed; owner decisions D1–D4; scorecard 14/16.
- Owner decisions on Q1–Q11 recorded (addendum in session-2a notes): AI investigation + email drafting P0; tracker import + controlled write-back. Scope **approved**: `docs/PRODUCT_REQUIREMENTS.md` v2; sync design `docs/SHEETS_SYNC.md`; data model `docs/DATA_MODEL.md`; ADR-021, ADR-022.
- Consolidated: [`docs/discovery/discovery-summary.md`](docs/discovery/discovery-summary.md), [`docs/PRODUCT_REQUIREMENTS.md`](docs/PRODUCT_REQUIREMENTS.md), [`docs/RECONCILIATION_POLICY.md`](docs/RECONCILIATION_POLICY.md); ADR-015…020.

## Next (in order)
1. Owner: confirm the email interpretation (confirmed drafts are sent via Gmail; no auto-send) or say "draft only".
2. Owner: send the customer brief (v2) to the mentor for approval; paste the reply into the brief.
3. Claude Code: **Day 1 code foundation** (skeleton, auth with roles, job queue, CI). Allowed now: problem statement and metric are agreed and committed.
4. Owner + Claude: **Discovery Session 2B** on Day 2: walkthrough + "before" timing (Set A) with synthetic documents.
5. Owner: Day 0 accounts: Google Cloud project per ARCHITECTURE F11 checklist (add Google Picker API key), spend-capped API keys, hosting choice.
6. Check free disk space before Day 2–3 (local Docker); not urgent.

## Blockers / waiting on
- Mentor approval of the customer brief.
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
