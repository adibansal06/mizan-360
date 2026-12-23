# Consolidated Discovery Record

> **Engagement type:** simulated customer engagement (mentor-permitted). The project owner role-played Northline's AP Executive; Claude interviewed. Sources: `session-1-2026-12-23.md`, `session-2a-2026-12-23.md`.
> **Evidence labels:**
> - **Confirmed (simulated):** stated by the role-playing customer in a logged session. Valid for *this engagement*, **not** validated with a real AP team.
> - **Owner decision:** decided by the project owner as product owner.
> - **Assumption:** not stated in any session; must not be presented as a finding.
> - **Needs real-world validation:** should be checked with a working AP executive or finance team before any real-world claim.

**Updated:** 2026-12-23

## 1. Customer context

| Finding | Label |
|---|---|
| Fictional company: Northline Industrial Supplies, mid-size distributor, Ludhiana | Assumption (brief) |
| ERP / system of record: **TallyPrime** (POs, GRNs, invoice status) | Confirmed (simulated) |
| Invoices arrive as PDFs in a **shared Gmail (Google Workspace) AP inbox**; some via supplier portals | Confirmed (simulated) |
| Pending mismatches tracked in a **shared Google Sheet** (vendor, invoice no., PO no., discrepancy, responsible person, status, last follow-up, awaited response) | Confirmed (simulated) |
| Coordination via email, WhatsApp, phone | Confirmed (simulated) |
| About 40 suppliers, 300–400 invoices/month | Assumption (brief); never stated in sessions |
| About 5–10 mismatched invoices per week | Confirmed (simulated), stated not measured · Needs real-world validation |
| 20–30 min active investigation per typical mismatch; hours over days for complex ones; worst up to about a week elapsed | Confirmed (simulated), stated not measured · Needs real-world validation |

## 2. Problems (in priority order as described)

1. Manually assembling invoice, PO, GRN and communications to understand one discrepancy. *(Confirmed, simulated)*
2. Tracker goes stale: ERP, email and WhatsApp updates aren't reflected in the sheet; no single reliable view of pending issues, history and owner. *(Confirmed, simulated)*
3. No structured assignment of exceptions or tracking of responses; manual reminders. *(Confirmed, simulated)*
4. Most common discrepancies: quantity mismatch, price difference, duplicate invoice, incorrect GST. *(Confirmed, simulated)*
5. Reconstructing *why* an invoice was held or approved weeks later is slow; the explanation lives in email. *(Confirmed, simulated)*

## 3. Agreed problem statement and metric
See `session-2a-2026-12-23.md` Part 1, *agreed before any product code.*
- **Primary metric:** median active investigation minutes per mismatched invoice (Set A manual vs Set B Mizan, 5 each, similar complexity).
- **Safety checks:** 0 missed discrepancies; 0 incorrect invoices marked matched.
- **Recorded separately:** waiting time.
- **Target:** ≥ 50% reduction (a goal, not a result).

## 4. Red lines (confirmed, simulated)
Never pay for goods not received and accepted · never process an invoice twice · never auto-approve a significant mismatch · no unauthorised change to PO/GRN/invoice/reconciliation outcome · never change supplier bank/payment details from an unverified email (**Mizan stores no bank details and makes no payments**) · no unauthorised access to financial documents · complete record of who decided what, when and why · prefer holding a genuine invoice over releasing a wrong payment.

## 5. Business rules (confirmed, simulated) → `docs/RECONCILIATION_POLICY.md`
Price ≤ 1% **and** ≤ ₹50/unit · quantity tolerance 0 against cumulative **accepted** receipts · ₹1 total rounding · GST rate / tax-head / GSTIN errors always reviewed · goods without PO held; services without PO → Finance Manager · revised invoices supersede and link · suspected duplicates → review state, cleared only with a reason · corrector ≠ sole approver · policies configurable with versioning, audit, validation, prospective application, protected critical controls.

## 6. Owner decisions
D1 Google Picker for the existing tracker (least privilege) · D2 exception ownership and follow-up · D3 revised-invoice linking · D4 focused policy settings screen · MVP priority list (8 items) · scorecard 14/16. See `DECISIONS.md` ADR-015…ADR-020.

## 7. Still unanswered → `docs/PRODUCT_REQUIREMENTS.md` §6

## 8. What needs real-world validation before any real-world claim
- Volumes and times (5–10/week; 20–30 min) come from role-play, not observation.
- Whether real AP teams keep the tracker in Google Sheets (vs Excel files) and Gmail (vs Outlook).
- Whether ₹1 / 1% / ₹50 tolerances are typical.
- Whether Finance Manager approval applies to all held invoices or above an amount threshold.
- The before/after metric will be measured with the owner as participant, so it is a **simulated measurement** and must be reported as such.
