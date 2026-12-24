# Reconciliation Policy Specification

> **Status:** v2 · 2026-12-23 (owner decisions Q4–Q11 applied). Defaults are **confirmed (simulated)** in Discovery Session 2A unless marked *assumption*. Engine design: `docs/ARCHITECTURE.md` F5. Decisions: ADR-004, ADR-018, ADR-019.

## 1. Principles
1. Rules are **deterministic code**. The LLM never evaluates, overrides or explains-away a rule result.
2. Money and quantities are `Decimal` / `NUMERIC`. Rounding: **half-up to 2 decimals at invoice-line level**, applied identically everywhere (confirmed Q9).
3. Missing or untrusted inputs produce `INCOMPLETE` or `NEEDS_REVIEW`, **never a pass**.
4. Within-tolerance on one rule never authorises payment if any other rule fails.
5. Every result records: rule id, rule version, **policy version**, inputs compared, actual variance, threshold applied, outcome, reason.

## 2. Matching mode (per PO line)
| Situation | Mode / outcome |
|---|---|
| PO line `receipt_required = true` (goods) | Three-way: invoice vs PO vs cumulative **accepted** GRN |
| PO line `receipt_required = false` (services) | Two-way: invoice vs PO |
| Goods, no accepted GRN yet | `INCOMPLETE (awaiting_receipt)`; never falls back to two-way |
| Goods invoice, no valid PO | `HOLD (no_po_goods)` until procurement identifies the PO |
| Service invoice, no PO | `NEEDS_REVIEW (non_po_service)` → Finance Manager / department head |

## 3. Rules and defaults

| Rule ID | Check | Default | Configurable? | Fails as |
|---|---|---|---|---|
| `PRICE_VARIANCE` | Invoice unit price vs PO unit price | Pass only if variance ≤ **1%** of PO price **and** ≤ **₹50**/unit | Yes (% and ₹) | `MISMATCH` |
| `QTY_VS_RECEIVED` | Cumulative invoiced (this + earlier non-rejected invoices) ≤ cumulative accepted received | Tolerance **0** units | Yes, **guarded** (see §5) | `MISMATCH` |
| `QTY_VS_ORDERED` | Cumulative invoiced ≤ ordered (two-way) | Tolerance 0 | Yes, guarded | `MISMATCH` |
| `LINE_ARITHMETIC` | qty × price − discount = line amount | ≤ ₹1.00 | Yes (₹) | `MISMATCH` |
| `TOTALS` | Σ lines, tax, round-off, grand total | ≤ **₹1.00** | Yes (₹) | `MISMATCH` |
| `EXTRA_CHARGE` | Freight, packing or other charge lines not supported by the PO | Always flagged; never absorbed by price tolerance (Q6) | **Protected** | `NEEDS_REVIEW` |
| `PARTIAL_INVOICE` | Invoiced qty below accepted qty | Allowed (Q7); counts toward cumulative invoiced | — | Pass |
| `GST_RATE` | Line rate vs header rate; rate is a valid GST slab | Exact | **Protected** | `NEEDS_REVIEW` |
| `GST_HEAD` | Intra-state → CGST+SGST; inter-state → IGST | Exact | **Protected** | `NEEDS_REVIEW` |
| `GSTIN_VALID` | Supplier GSTIN structure + checksum; state code consistent | Exact | **Protected** | `NEEDS_REVIEW` |
| `VENDOR_CONSISTENCY` | Invoice vendor = PO vendor = GRN vendor | Exact | **Protected** | `MISMATCH (vendor_po_mismatch)` |
| `CURRENCY` | Invoice currency = PO currency | Exact | **Protected** | `MISMATCH` |
| `UNIT` | Invoice unit = PO unit (no conversion) | Exact | **Protected** | `NEEDS_REVIEW` |
| `DUPLICATE_HARD` | Same supplier + normalised invoice number + financial year | Exact | **Protected** | `HOLD (duplicate)`; blocked if confirmed |
| `DUPLICATE_SOFT` | Same supplier and PO, similar amount, close dates, or near-identical number | Same supplier, amount within ±1%, invoice dates within 7 days, plus invoice-number similarity and same PO as extra signals (confirmed Q8) | Window and % configurable | `NEEDS_REVIEW (possible_duplicate)` |
| `TRUST_GATE` | All critical extracted fields verified or human-confirmed | Required | **Protected** | `NEEDS_REVIEW` |

**Outcomes:** `MATCHED` · `MATCHED_WITHIN_TOLERANCE` · `MISMATCH` · `INCOMPLETE` · `NEEDS_REVIEW` · `HOLD`. Invoice outcome = worst line/rule outcome.

## 4. Revised invoices and credit notes
- A revised invoice is linked to the original via `supersedes_invoice_id`, with a reason. The original is kept with status `superseded`; nothing is overwritten.
- The revised invoice is **reconciled again** from scratch; the original's decisions don't carry over.
- The hard-duplicate rule ignores a declared supersession pair; any other match still triggers review.
- Credit notes (confirmed Q10): attached to the related case as **supporting evidence**, viewable beside the invoice. They **never automatically change** the original invoice, PO or any payment record; no credit-note arithmetic in the MVP.

## 5. Policy configuration (settings screen)
- **Who:** Finance Manager or Admin only (server-side permission check).
- **What:** only rules marked *Configurable* above. **Protected** rules can't be disabled or relaxed in the UI.
- **Validation:** % in [0, 10]; ₹ amounts ≥ 0 with ≤ 2 decimals; rounding tolerance ≤ ₹10; quantity tolerance > 0 requires a written reason **and** a second confirmation; contradictory or empty values rejected *(limits are assumptions, adjustable)*.
- **Versioning:** each save creates a new immutable `rule_configs` version (editor, timestamp, reason, diff from previous). Old versions are never edited.
- **Prospective only:** a new version applies to reconciliation runs started after activation. Existing runs, decisions and synced rows are unchanged. Re-reconciling an *open* case under the new version is an explicit, audited user action.
- **Explainability:** every result shows the applicable threshold and policy version.

## 6. Who may do what
| Action | AP Executive (clerk) | Finance Manager (manager) | Admin |
|---|---|---|---|
| Investigate, correct extracted fields, assign/follow up, recommend | ✓ | ✓ | — |
| **Clear a fully matched invoice** (`MATCHED` / within tolerance, no open duplicate review) | ✓ (not if they corrected a critical field) | ✓ (not if they corrected a critical field) | — |
| Clear a **suspected** duplicate (with reason) | ✓ | ✓ | — |
| Approve / hold / reject **any held invoice, regardless of amount** (no threshold, Q5); authorise exceptions | — | ✓ (not if they corrected a critical field) | — |
| Change policy settings | — | ✓ | ✓ |
| Confirm and send a vendor email | ✓ | ✓ | — |

**Client apps (API keys)** can do none of the actions above except request an investigation. They can also upload documents and read results. Corrections, decisions, emails and settings always need a logged-in person (ADR-025).

**Reading and uploading:** all three roles can read records; AP Executive and Finance Manager can upload *(assumption, 24 Dec; the sessions didn't cover this)*.

**Corrector cannot clear own corrections:** if a user corrected any critical field (quantities, prices, amounts, PO number, GSTIN) on an invoice, a **different** user must clear or approve it, even if it now matches.

Procurement and warehouse act **outside Mizan** (in Tally). In Mizan they appear as the "waiting on" party on a case, not as logged-in users.
