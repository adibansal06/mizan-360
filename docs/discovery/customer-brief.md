# Customer Brief — Simulated Customer Engagement

> **Status:** v2 · 23 Dec 2026 (updated after Discovery Sessions 1 and 2A; v1 assumptions corrected below) · Authored by the project team (mentor-permitted). **Team-authored with mentor permission (reported by the owner, 23 Dec 2026).**
> **Nature:** This is a *simulated* customer. The company and people are fictional. Every number marked **(assumption)** is a working hypothesis to be tested in discovery. None of them is a measured fact, and none may be quoted as one in the README, case study or resume.

---

## 1. Customer

| Item | Detail |
|---|---|
| Organisation (fictional) | **Northline Industrial Supplies Pvt. Ltd.**: a mid-size distributor of industrial tools, fasteners and consumables, Ludhiana, Punjab |
| Buys from | About 40 active suppliers **(assumption)** across Punjab, Haryana, Delhi NCR and Gujarat (both intra-state and inter-state GST) |
| Purchase types | **Goods** (stock items received at the warehouse → GRN raised) and **services** (maintenance, transport, calibration → no GRN) |
| Volume | About 300–400 supplier invoices a month; about 10–15% have some discrepancy **(assumption)** |
| Currency / language | INR; English-language documents |

## 2. People (roles, not real persons)

| Role | Responsibility | Relationship to Mizan |
|---|---|---|
| **AP Executive** (primary user) | Receives supplier invoices, checks them against PO and GRN, chases vendors on mismatches, records outcomes | Uploads, reviews extraction, investigates exceptions, drafts vendor emails |
| **Finance Manager** (approver) | Approves invoices for payment, decides on disputed invoices | Records decisions; only role allowed to approve and sync |
| Procurement Officer | Raises POs, negotiates prices | Source of POs; consulted on price disputes |
| Warehouse In-charge | Receives goods, raises GRNs with accepted/rejected quantities | Source of GRNs |

> **v2 corrections from discovery (confirmed, simulated):** POs, GRNs and invoice status live in **TallyPrime**; pending mismatches are tracked in a **shared Google Sheet**; the AP inbox is **Gmail (Google Workspace)**; some invoices arrive via supplier portals. Agreed problem statement, metric and rules: `session-2a-2026-12-23.md`, `../RECONCILIATION_POLICY.md`. Sections 3, 5 and 9 below are the original v1 hypotheses, kept for history.

## 3. Current workflow (v1 hypothesis — superseded by discovery)

1. Supplier invoices arrive by email as PDFs (some digital, some scanned or photographed).
2. The AP Executive downloads each one and finds the PO in the purchase register (Excel exported from the accounting system) and the GRN in the warehouse's Google Sheet.
3. The executive compares vendor, PO number, items, quantities, unit prices, tax and totals **by eye**.
4. On a mismatch, they email the vendor or the procurement officer and wait; the thread lives in Gmail.
5. The outcome (approve / hold / reject, and any adjusted amount) is typed into the **AP Register** Google Sheet.
6. The Finance Manager reviews the AP Register and approves for payment.

## 4. Pain points (hypotheses to test in discovery)

| # | Pain | Why it matters |
|---|---|---|
| P1 | Investigating one mismatched invoice takes a long time: three documents, two spreadsheets and an email thread | Backlog at month-end |
| P2 | Partial deliveries are missed: invoice quantity matched against the PO instead of what was actually **received** | Paying for goods not received |
| P3 | Same goods billed twice across two invoices | Over-payment |
| P4 | Duplicate invoices (same number re-sent, or re-scanned) | Duplicate payment risk |
| P5 | Tax mistakes (wrong tax head, rate mismatch, totals not adding up) | Input-tax-credit problems later |
| P6 | No evidence trail: why a decision was made is buried in email | Audit difficulty, knowledge lost when staff change |
| P7 | Vendor clarification emails are written from scratch and sometimes quote wrong numbers | Rework, vendor confusion |

## 5. Systems the customer already uses

- **Gmail**: supplier invoices arrive here; vendor clarifications are sent from here.
- **Google Sheets**: AP Register (outcomes) and the warehouse GRN register.
- Excel exports of POs from the accounting system.
- *Out of scope for Mizan:* payments, writing into the accounting system, any bank integration.

## 6. Success metric (proposed — to be agreed in Discovery Session 2)

**Primary:** median minutes for the AP Executive to **investigate and resolve one mismatched invoice**: from opening the invoice to (a) recording a decision with its reason and (b) having a correct vendor clarification email ready. Measured manual vs Mizan-assisted on two matched sets of 5 discrepant cases (see the timing protocol in `discovery-script.md`).

**Secondary (safety):** number of seeded discrepancies **missed** in the same test batches (target 0; actual reported).

## 7. What must never happen (customer's red lines)

1. Paying, or approving for payment, goods that were not received (accepted).
2. A vendor email sent without the AP Executive explicitly confirming its exact text and recipient, or sent to the wrong vendor.
3. Anything written to the AP Register without a Finance Manager decision.
4. A calculated difference treated as the final payable amount without a human decision and reason.
5. Supplier or company financial data appearing in logs, the public repository or the demo.
6. The system inventing a value (amount, date, PO number) that isn't on the document.

## 8. Scope agreed for this engagement (proposed)

**One workflow for one user group:** *a mismatched supplier invoice → resolution*, for the AP team (executive + manager). The vendor directory, Ask Mizan and analytics are views over the same records, not separate workflows.

## 9. Policies the customer must decide (to be confirmed in Session 2; until then labelled "demo assumption")

| Policy | Demo assumption |
|---|---|
| Price tolerance | ≤ 1% **and** ≤ ₹50 per unit |
| Quantity tolerance | 0 units (cannot be invoiced beyond what was accepted) |
| Rounding | Half-up to 2 decimals per line; totals from rounded lines; total tolerance ₹1.00 |
| Invoices without a PO | Allowed only for services; flagged for manager review |
| When an invoice is wrong | Hold and request a credit note / revised invoice; adjusted approval only with a manager-entered amount and reason |
| Goods vs services | Goods lines need a GRN (three-way); service lines are two-way |

## 10. Data for this engagement

- No real customer data. Documents are **synthetic**, printed in page layouts we designed ourselves from the standard fields of a GST invoice (with fictional companies, identifiers and amounts). No real or downloaded invoice format is copied. See `data/SOURCES.md` and `docs/edge-cases.md`.
- Real documents are used only with explicit permission, anonymised, kept in the git-ignored `data/private/` folder, and never committed.

---

**Team-authored with mentor permission (reported by the owner, 23 Dec 2026).**
