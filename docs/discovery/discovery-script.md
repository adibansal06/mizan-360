# Discovery Script and Session Protocol

> Simulated session: the project owner role-plays the AP Executive (using customer-brief.md as the role card); Claude interviews. The owner may also role-play the Finance Manager where noted. Answers come only from the owner; nothing is invented. Before/after timing is done by the owner; this is stated as a limitation. The owner should answer from the role and may **disagree with the brief**. Disagreements are valuable and must be recorded.
> **Rules:** show, don't tell. Never write an answer the participant didn't give. Write notes up within 24 hours. Remove real names (use roles).

---

## Before Session 1 — preparation checklist

- [ ] Participant has read the brief (send it the day before).
- [ ] Two **practice case sets** ready (invoice + PO + GRN as PDFs, synthetic), plus a mock PO register (Excel) and GRN register (Google Sheet). One should have an obvious discrepancy, one a subtle one.
- [ ] Stopwatch, screen recording (optional, with consent), and this script open.
- [ ] A blank copy of the notes template (end of this file).

---

## Session 1 — Understand the work (30 minutes)

**Goal:** observe the current workflow, collect pain points with frequency and cost, and confirm the systems involved.

| Time | Activity |
|---|---|
| 0–3 min | Purpose and consent: "We're building a tool for invoice exception handling. I want to see how you do it today. There are no wrong answers." |
| 3–13 min | **Show, don't tell:** the participant resolves the two practice case sets using only the PDFs, the registers and a Gmail draft. Interviewer silently notes every step, tool switch and hesitation. Time each case. |
| 13–27 min | The 10 questions below. |
| 27–30 min | Summarise back what you heard; book Session 2. |

### The 10 discovery questions (from the FDE guidelines, adapted to AP)

1. **Walk me through the last time** you handled an invoice that didn't match. Step by step: what did you open first?
2. **How often** do mismatched invoices happen, and **how long** does one take you? (Ask for a range and the worst case.)
3. **Where does the data come from, and where does it end up?** (Email? Which registers? Who updates the AP Register?)
4. **What goes wrong most often**, and **what does a mistake cost**? (Ask for one concrete example of each pain, P1–P7.)
5. **Which tools** do you already use? (Gmail, Sheets, Excel, Tally/ERP, WhatsApp?)
6. **Who else touches this work?** (Procurement, warehouse, manager: when and how?)
7. **If this were solved, what would be different next month?**
8. **What must never happen?** (Wrong payment? Email to the wrong vendor? Data leak?)
9. **Can you share 20–50 examples** with names hidden? (In this engagement: "Which kinds of documents and mistakes should our samples include?")
10. **When can we meet again** to see a first version?

### Probes to use when an answer is vague
- "Can you show me?" · "What happened the last time?" · "How do you know it's wrong?" · "What do you do when the GRN isn't there yet?" · "Who decides the final amount?"

---

## Session 2A — Agree the problem, metric and rules (done 23 Dec)

**Status:** done on 23 Dec, before any code. Notes: [`session-2a-2026-12-23.md`](session-2a-2026-12-23.md).
**Goal:** written problem statement, **one agreed metric with a measurement protocol**, red lines, policy decisions, scorecard.

1. Read back the Session 1 notes; correct anything wrong.
2. Agree the **problem statement** (draft below; edit it with the participant's words).
3. Agree the **metric** and the timing protocol (under Session 2B).
4. Walk through §7 (red lines) and §9 (policies) of the brief; record each decision as *customer decision (simulated)* or *still a demo assumption*.
5. Score the problem together on the 16-point scorecard (below).

### Draft problem statement (to edit in session)
> The AP Executive at a mid-size distributor spends too long investigating mismatched supplier invoices because the invoice, PO, GRN, registers and vendor emails live in different places, and partial deliveries and repeat billing are easy to miss. We will reduce the time to investigate and resolve one mismatched invoice while missing no discrepancies, without any payment decision or vendor email happening without human approval.

### Scorecard (score together; 0 / 1 / 2 each)

| Criterion | Score | Reason (participant's words where possible) |
|---|---|---|
| Real user | | (Simulated customer; mentor-permitted. Expect 1.) |
| Frequency | | |
| Messy data | | |
| Existing system (Gmail, Sheets) | | |
| Clear metric | | |
| AI is necessary | | |
| Risk to manage | | |
| Fits the timeline (one workflow, one user group) | | |
| **Total (need ≥ 12)** | | |

---

## Session 2B — Walkthrough and "before" timing (Day 2)

**Goal:** observe the manual workflow on synthetic documents and record the manual baseline on **synthetic Set A**.

1. State at the start that all documents are synthetic.
2. **Walkthrough (show, don't tell; moved from Session 1):** the participant resolves the practice case sets using only the PDFs, the registers and a Gmail draft. Interviewer silently notes every step, tool switch and hesitation.
3. **Baseline timing:** the participant resolves Set A (5 discrepant cases) manually; record per-case times. *If time runs out, finish timing in a separate 30-minute slot the same day.*

### Timing protocol (before/after measurement)

- **Two matched sets** of 5 discrepant cases, **Set A** and **Set B**, of equal difficulty: each set has the same mix (1 price variance, 1 quantity over received, 1 missing GRN, 1 duplicate, 1 tax/total error). Using different but equivalent sets avoids the participant "remembering" answers.
- **Before (manual), Session 2:** Set A using PDFs, registers and Gmail.
- **After (Mizan), Day 9:** Set B using Mizan. *(Optional fairness check if time allows: also time Set A in Mizan and Set B manually, to cancel out any difference between the sets.)*
- **Clock starts** when the participant opens the invoice; **clock stops** when the decision and reason are recorded **and** a correct vendor email draft is ready (or "no email needed" is recorded).
- **Same correctness checklist in both conditions** (see `docs/PRODUCT_REQUIREMENTS.md` §4): discrepancy type and line, amounts/quantities, references, the right request, the right vendor. A case is finished only when every box is ticked; time spent fixing a wrong AI draft counts toward Mizan's time.
- **Mizan condition** uses the AI investigation panel and the AI email draft; **manual condition** works it out and writes the email by hand.
- **Record per case:** time (mm:ss), decision, whether the discrepancy was correctly identified, any errors in the email.
- **Report:** median and range per method, plus missed discrepancies. Raw sheet committed to `docs/impact/`.
- **Known limitation to state in the report:** the participant is the project owner in role, who also does the before/after timing, not a working AP professional; n = 5 per method.

---

## Notes template (copy to `docs/discovery/session-N-YYYY-MM-DD.md`)

```markdown
# Discovery Session N — YYYY-MM-DD
Format: simulated customer engagement · Interviewer: Claude · Participant: project owner in role of AP Executive
Duration: __ min · Written up: YYYY-MM-DD HH:MM (within 24 h)

## Observed workflow (steps as seen)
1. ...
## Time per task (as observed / as stated — label which)
- Practice case 1: mm:ss (observed)
## Answers to the 10 questions (participant's words, lightly cleaned)
1. ...
## Pain points confirmed / rejected / new
## Disagreements with the brief
## Decisions made (customer decision, simulated) and open questions
## Agreed metric (Session 2A only)
## Next meeting
```
