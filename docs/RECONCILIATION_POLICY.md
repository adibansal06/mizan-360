# Reconciliation Policy Specification

> **Status:** v3 · 2026-12-24 (owner decisions Q4–Q11 and rulings R1–R4 applied; **R3 and R4 are *assumptions***, until a real accounts payable person confirms them; a role-played Session 2B doesn't count). Rulings E1–E3 added 2026-12-25. Withdrawn documents (§4a, ADR-031) and the notes on configurable limits (§5) added 2026-12-26. Defaults are **confirmed (simulated)** in Discovery Session 2A unless marked *assumption*. Engine design: `docs/ARCHITECTURE.md` F5. Decisions: ADR-004, ADR-018, ADR-019, ADR-030.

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
| No valid PO, not yet marked goods or service | `HOLD (awaiting_classification)` until a logged-in user marks it; then the goods or service row below applies. Mizan never guesses. Marking re-runs reconciliation and is **not** an approval *(R3, assumption)* |
| Goods invoice, no valid PO | `HOLD (no_po_goods)` until procurement identifies the PO |
| Service invoice, no valid PO | `NEEDS_REVIEW (non_po_service)` → Finance Manager decides, and can ask the department head |

**Lines without a PO:** when there is no valid PO, the invoice lines have no outcome (null), because there is nothing to compare them with. Only the invoice gets an outcome.

## 3. Rules and defaults

| Rule ID | Check | Default | Configurable? | Fails as |
|---|---|---|---|---|
| `PRICE_VARIANCE` | Invoice unit price vs PO unit price | Pass only if variance ≤ **1%** of PO price **and** ≤ **₹50**/unit. A price below the PO price counts the same as one above it *(assumption, to confirm with a real accounts payable person)* | Yes (% and ₹) | `MISMATCH` |
| `QTY_VS_RECEIVED` | Cumulative invoiced (this + earlier invoices that are not rejected, superseded or withdrawn, R1 and §4a) ≤ cumulative accepted received | Tolerance **0** units | Yes, **guarded** (see §5) | `MISMATCH` |
| `QTY_VS_ORDERED` | Cumulative invoiced (same count as `QTY_VS_RECEIVED`, R1) ≤ ordered (two-way) | Tolerance 0 | Yes, guarded | `MISMATCH` |
| `LINE_ARITHMETIC` | qty × price − discount = line amount | ≤ ₹1.00 | Yes (₹) | `MISMATCH` |
| `TOTALS` | Σ lines, tax, round-off, grand total | ≤ **₹1.00** | Yes (₹) | `MISMATCH` |
| `EXTRA_CHARGE` | Freight, packing or other charge lines not supported by the PO | Always flagged; never absorbed by price tolerance (Q6) | **Protected** | `NEEDS_REVIEW` |
| `PARTIAL_INVOICE` | Invoiced qty below accepted qty | Allowed (Q7); counts toward cumulative invoiced | — | Pass |
| `GST_RATE` | Line rate vs header rate; rate is a valid GST slab; line rate = rate of the order's line *(assumption: `NEEDS_REVIEW` and not a mismatch, because a rate can change by law after the order)* | Exact | **Protected** | `NEEDS_REVIEW` |
| `GST_HEAD` | Intra-state → CGST+SGST; inter-state → IGST | Exact | **Protected** | `NEEDS_REVIEW` |
| `GSTIN_VALID` | Supplier GSTIN structure + checksum; state code consistent | Exact | **Protected** | `NEEDS_REVIEW` |
| `BUYER` | Buyer's GSTIN on the invoice and on the order have the same PAN *(assumption)* | Exact; another state of the same company passes | **Protected** | `NEEDS_REVIEW` |
| `VENDOR_CONSISTENCY` | Invoice vendor = PO vendor = GRN vendor | Exact | **Protected** | `MISMATCH (vendor_po_mismatch)` |
| `CURRENCY` | Invoice currency = PO currency | Exact | **Protected** | `MISMATCH` |
| `UNIT` | Invoice unit = PO unit (no conversion) | Exact | **Protected** | `NEEDS_REVIEW` |
| `DUPLICATE_HARD` | Same supplier + normalised invoice number (defined below) + financial year | Exact | **Protected** | `HOLD (duplicate)`; blocked if confirmed |
| `DUPLICATE_SOFT` | Same supplier, similar amount and close dates, **and** at least one of: same PO, or similar invoice number *(R4, assumption)* | Same supplier, amount within ±1% and invoice dates within 7 days, **and** at least one of: same PO, or similar invoice number *(R4, assumption)*. Known risk: a duplicate with a different PO and a very different number isn't flagged | Window and % configurable | `NEEDS_REVIEW (possible_duplicate)` |
| `TRUST_GATE` | All critical extracted fields verified or human-confirmed. Critical fields here (E1, as in ARCHITECTURE F3): supplier GSTIN, invoice number, invoice date, PO reference, line quantity, price and amount, and totals | Required | **Protected** | `NEEDS_REVIEW` |

**Outcomes:** `MATCHED` · `MATCHED_WITHIN_TOLERANCE` · `MISMATCH` · `INCOMPLETE` · `NEEDS_REVIEW` · `HOLD`. Invoice outcome = worst line/rule outcome, and **every reason is kept** (R2). Worst first: `HOLD` → `MISMATCH` → `INCOMPLETE` → `NEEDS_REVIEW` → `MATCHED_WITHIN_TOLERANCE` → `MATCHED`. The order is our design choice.

**Normalised invoice number (*assumption*), for `DUPLICATE_HARD` and R4:** ignore case, spaces and punctuation; keep leading zeros. So `inv 0045` and `INV-0045` are the same number, but `INV-0045` and `INV-45` are not. Known limit: ignoring punctuation makes `1-11` and `11-1` equal, so a person must check the hold.

**Similar invoice number (R4, *assumption*).** `DUPLICATE_HARD` is checked first. Otherwise two numbers are similar if any of these is true:
- they are identical once normalised (for example the same number on 31 March and 1 April, so in different financial years);
- they are equal once leading zeros are stripped from each run of digits **before** punctuation is removed (`INV/2026/007` and `INV/2026/7`). `DUPLICATE_HARD` still keeps leading zeros;
- once normalised, they differ by one character added, removed or changed, or by two neighbouring characters swapped.

A similar number gives `NEEDS_REVIEW (possible_duplicate)`, only together with the other R4 conditions; it is never a hard duplicate by itself. Known side effect: consecutive numbers such as 1001 and 1002 count as similar, so two genuine invoices from one supplier with near-equal amounts within 7 days go to review.

**Unconfirmed vendor (E2):** an invoice whose vendor is new (`unverified`), or only suggested as a match, is `NEEDS_REVIEW (vendor_unconfirmed)` until a human confirms the vendor. `VENDOR_CONSISTENCY` runs only once the vendor is confirmed, so an unconfirmed vendor is not a mismatch.

**Which vendor a document belongs to (27 Dec).** An invoice, order or receipt finds its vendor in the same way:
- **GSTIN valid, found on the page or given by a person, and known:** linked by itself. If that vendor isn't confirmed yet, the document still waits for the confirmation.
- **New GSTIN of a known company (same PAN):** only suggested, as "same company, new GST registration".
- **No usable GSTIN:** confirmed vendors with a similar name are suggested. A name alone never links.
- **Usable GSTIN of an unknown company:** a new `unverified` vendor. Without a usable GSTIN no vendor is created, and a GSTIN that isn't usable is never saved to one.
- **A GSTIN that a person typed or confirmed, but that isn't found on the page,** can find an existing vendor. It never creates one and is never added to one. The same goes for a name.
- **A corrected GSTIN looks for the vendor again.** A link made by the old GSTIN is removed. A link made by a person stays only if the new GSTIN has the same PAN (or none is printed); otherwise it is removed too, and the audit event says why.
- **An unconfirmed vendor that no document uses any more** is offered nowhere, because its GSTIN may have been a misreading. A new document of the same company takes it over. Before a Finance Manager confirms it, the screen lists every GSTIN that will be accepted and names those that no document shows now.
- **A new vendor with a name like that of a confirmed vendor with another PAN** gets a warning before it is confirmed. It doesn't block.
- **Known limit:** a misread name that was already saved beside a vendor's GSTIN can't be deleted. It can only cause a wrong suggestion, never a link.
- **A GSTIN with another PAN is another company.** Linking such a document to an existing vendor is always refused. A Finance Manager can confirm it as a new vendor.

*Assumptions, to confirm with a real accounts payable person:* the supplier's GSTIN isn't usable if it equals the buyer's on the same document; names are similar from 0.5 (`pg_trgm`), at most three suggestions; confirming a known but unconfirmed company from a document with its new GSTIN also accepts that GSTIN.

**`VENDOR_CONSISTENCY` in detail** *(assumption, to confirm with a real accounts payable person)*: an order or receipt of a vendor with another PAN is a `MISMATCH`, also if that vendor isn't confirmed. Another GSTIN of the same vendor isn't one. If the vendor of the order or receipt isn't known, the result is `NEEDS_REVIEW (vendor_unknown)` and names the document. A person can link it.

**Every rule of this table runs since engine version 4 (28 Dec).** `backend/tests/test_every_rule.py` stops one invoice with each rule alone, and fails if this table gets a rule without a case. An invoice whose best result was `NEEDS_REVIEW (checks_not_built)` is checked again once.

**How the sums and the tax are checked** *(assumptions, to confirm with a real accounts payable person)*:
- **A value that is missing or not certain is never guessed.** The rule that needs it doesn't run, and the result says so. The trust gate gives the only reason for a critical field; other values give `NEEDS_REVIEW (value_needed)`.
- **`TOTALS`** also works out the tax from the rate. Rounding per line, once, or per half (CGST and SGST) is all right. The subtotal may be printed before or after the discount, and with or without the charges. A discount never adds, also when it is printed with a minus. The round-off itself must be within the limit.
- **`EXTRA_CHARGE`:** every charge goes to a person, because the charges of an order aren't read yet.
- **`GST_RATE`:** the valid rates are 0, 0.25, 1.5, 3, 5, 18 and 40%; the older 12% and 28% go to a person. The list is in `reconciliation/gst.py`. It follows Notification 9/2025-Central Tax (Rate) and its changes up to 2/2026, **read only in third-party copies**: check it against the official text.
- **`GST_RATE` and `BUYER` against the order** *(since engine version 4, 28 Dec; assumptions)*: before that, a wrong rate that added up, or an invoice for another company, was `MATCHED`. A lower rate counts the same as a higher one, and the sentence gives both rates and the difference in rupees on that line. A value that the order doesn't print stops nothing; an uncertain one is named. If the order prints the buyer's GSTIN and the invoice doesn't, a person must look.
- **`GST_HEAD`:** the place of supply decides. The state of the buyer's GSTIN is used only if no place is printed.
- **Two duplicates:** the one that came into Mizan later is stopped. A rejected invoice still counts as the other one. The 1% is of the other invoice's amount. Two invoices whose vendors are both only suggested aren't compared until one of them is linked; both are in review anyway.

**A case that closes by itself (28 Dec).** If the only reasons were `vendor_unconfirmed` or `checks_not_built` and the new check gives `MATCHED` or `MATCHED_WITHIN_TOLERANCE`, the case becomes `closed`, and the history says why. This is not a decision: nobody has cleared or approved the invoice. A case with any other reason, or one that a person has put on hold, stays open. If a later check finds something wrong, the case opens again.

**PO lookup while the vendor is unconfirmed:** the PO is looked up by its number within the same client (`org_id`), not only within the resolved vendor, and the link is provisional.
- **One PO found:** it counts as having a PO, so there is no `HOLD` for a missing PO. The outcome is at best `NEEDS_REVIEW (vendor_unconfirmed)`, and the other rules still run.
- **More than one PO found:** Mizan never picks one. `NEEDS_REVIEW`, and a person chooses. This is a safety net only: PO numbers are unique within a client, because the client issues its own POs *(assumption, to confirm with a real accounts payable person)*.
- **None found:** the no-valid-PO rules in §2 apply as usual.
- **Confirming the vendor re-runs reconciliation.** A PO that belongs to another vendor is then `MISMATCH (vendor_po_mismatch)`, as in REL-01.

**Duplicates while the vendor is unconfirmed (*assumption*):** both duplicate rules check against the suggested vendor, if there is one, and always run again after confirmation. Until then any match, even an exact one, is `NEEDS_REVIEW (possible_duplicate)`, not `HOLD`. After confirmation the normal rules apply.

## 4. Revised invoices and credit notes
- A revised invoice is linked to the original via `supersedes_invoice_id`, with a reason. The original is kept with status `superseded`; nothing is overwritten.
- A superseded invoice **doesn't count toward cumulative invoiced quantity**; only the latest revision counts (R1).
- The revised invoice is **reconciled again** from scratch; the original's decisions don't carry over.
- Both duplicate rules, hard and soft, ignore a declared supersession pair. Matches with any other invoice still count.
- Credit notes (confirmed Q10): attached to the related case as **supporting evidence**, viewable beside the invoice. They **never automatically change** the original invoice, PO or any payment record; no credit-note arithmetic in the MVP.

## 4a. Withdrawn documents (ADR-031)
For a wrong upload: an invoice, PO, GRN or credit note that should not be in Mizan.

- **Who:** AP Executive or Finance Manager, with a required reason *(assumption, to confirm with a real accounts payable person)*. A client app can't (403 `human_required`).
- **Nothing is deleted.** The file, the fields and the history stay. Who, when and why are stored, plus an audit event.
- **It no longer counts anywhere:** not as a PO, not in accepted or invoiced quantity, and not in duplicate checks.
- **Affected invoices are reconciled again.** Example: withdrawing the only GRN turns `MATCHED` into `INCOMPLETE (awaiting_receipt)`.
- **A withdrawn invoice** can't be cleared, approved or emailed about.
- **Withdrawing is not a decision** and writes nothing to the tracker.
- **Refused (409)** when the invoice, or an invoice that uses this PO or GRN, already has a clear, approve or reject decision, because a decision must keep the documents it was based on *(assumption, to confirm with a real accounts payable person)*. A `hold` doesn't block it.
- **More cases** *(assumption, to confirm with a real accounts payable person)*:
  - **A revised invoice is withdrawn:** the original counts again and is reconciled again. Its old decision doesn't come back, so it needs a new one. Restoring the revision is refused (409) if the original has been decided since.
  - **An invoice counted in another invoice's decision** can be withdrawn if it has no clear, approve or reject decision itself. The other decision doesn't change.
  - **A credit note** can't be withdrawn after its case is decided (409).
  - **The open case of a withdrawn invoice** closes with status `withdrawn`. Restore opens it again.
- **Restore** is possible, also with a reason, and reconciles again. It is needed because the same file can't be uploaded twice: uploading a withdrawn file again offers Restore, not only "duplicate".

## 5. Policy configuration (settings screen)
- **Who:** Finance Manager or Admin only (server-side permission check).
- **What:** only rules marked *Configurable* above. **Protected** rules can't be disabled or relaxed in the UI.
- **Validation:** % in [0, 10]; ₹ amounts ≥ 0 with ≤ 2 decimals; rounding tolerance ≤ ₹10; quantity tolerance > 0 requires a written reason **and** a second confirmation; contradictory or empty values rejected *(limits are assumptions, adjustable)*. Days: a whole number, 0 to 365 *(assumption)*. A reason is always required, not only for a quantity tolerance. The API and the screen check the same.
- **Versioning:** each save creates a new immutable `rule_configs` version (editor, timestamp, reason, diff from previous). Old versions are never edited.
- **Prospective only:** a new version applies to reconciliation runs started after activation. Existing runs, decisions and synced rows are unchanged. Re-reconciling an *open* case under the new version is an explicit, audited user action.
- **Saving is that action (Day 8).** Nobody may decide on a result with older limits, so saving also queues a check of every open invoice, each order once, in the same transaction. The screen gives the number of open invoices before the person saves, and the audit event `limits.changed` holds that number with the old and new values. An invoice on hold is open. A decided invoice keeps its result.
- **Two people at once:** the second one is told, and nothing is overwritten (`409 limits_changed`).
- **Explainability:** every result shows the applicable threshold and policy version.
- **No limit in the code:** the matching code receives the client's active policy as an input. Each client has one default version, with the defaults in §3, from the start. It is marked as a system default and has no human author; every later version needs a person. Every result stores the policy version and the limit used, from the first result on.
- **Safe extension:** a new setting is a new key with a default that keeps today's behaviour, so old results still replay the same. Protected rules stay protected.

## 6. Who may do what
| Action | AP Executive (clerk) | Finance Manager (manager) | Admin |
|---|---|---|---|
| Investigate, correct extracted fields, assign/follow up, recommend | ✓ | ✓ | — |
| Mark an invoice with no valid PO as goods or service *(R3, assumption)*: same roles that correct extracted fields, never client apps | ✓ | ✓ | — |
| **Clear a fully matched invoice** (`MATCHED` / within tolerance, no open duplicate review) | ✓ (see "Who may not decide") | ✓ (see "Who may not decide") | — |
| Link a document to a vendor that is **already confirmed**, or change that choice until an invoice that uses it is finally decided | ✓ | ✓ | — |
| Say that an order's line is a **service**, or confirm it on an unsure value *(assumption, to confirm with a real accounts payable person: a service needs no goods receipt, so this skips that check)* | — | ✓ | — |
| **Confirm a new vendor**, or add a new GSTIN to a known one *(assumption, to confirm with a real accounts payable person: a fake vendor is a common fraud, so the person who enters invoices shouldn't accept it)* | — | ✓ | — |
| Clear a **suspected** duplicate (with reason) | ✓ | ✓ | — |
| Withdraw or restore a document (with reason) *(assumption, §4a)* | ✓ | ✓ | — |
| Approve an invoice that doesn't match, **regardless of amount** (no threshold, Q5) | — | ✓ (see "Who may not decide") | — |
| Hold or reject **any** invoice, also one that matches | — | ✓ | — |
| Change policy settings | — | ✓ | ✓ |
| See the system's health *(Day 8)* | — | — | ✓ |
| Confirm and send a vendor email | ✓ | ✓ | — |
| Add or remove a vendor's email address | — | ✓ | — |

**Client apps (API keys)** can do none of the actions above except request an investigation. They can also upload documents and read results. Corrections, withdrawals, decisions, emails and settings always need a logged-in person (ADR-025).

**Reading and uploading:** all three roles can read records; AP Executive and Finance Manager can upload *(assumption, 24 Dec; the sessions didn't cover this)*.

**Correcting a value.**
- A person can confirm a value, correct it, or say that a header field isn't printed (never the number, the date or the grand total). A change needs a reason. What was read is kept, and the rules check a person's value like any other.
- **Not found on the page:** a value that a person typed or confirmed, and that isn't in the document's text, is marked on the document and on the result. The mark blocks nothing, because on a poor scan the text may simply be unreadable. It is found if it stands anywhere on the document, so the mark doesn't say that it stands in the right place.
- **Changed values on the result:** the result names every critical field, item code, goods or service, and buyer's GSTIN where another value counts than the one that was read, wherever the new one was found. That includes "not printed" for something that was read, and a value given where nothing certain was read. A critical field where nothing was read is named too once a person marks it "not printed", because that lifts the trust gate. It shows what was read, what counts now, who changed it and the reason, for the invoice, its order, its receipts and earlier invoices. A value that was put back isn't named. This blocks nothing either.
- **An unreadable page** keeps the document in review, whatever is confirmed, because a row on it could be missing.
- **Known limit:** a row can't be added or deleted. If one is missing, a Finance Manager must put the invoice on hold. `TOTALS` notices a missing row when the subtotal no longer fits (28 Dec).
- **After a decision:** an invoice with a final decision can't be corrected (409). An order or a receipt can't once an invoice that uses it, under the old or the new order number, is cleared or approved. A rejected invoice doesn't block that.
- **Why §4a is stricter:** a withdrawal is refused after a reject too, because it takes the whole document away from the decision. A correction leaves the document, the old value and the rejected result with its own copy of the values. Without this difference, one rejected invoice would stop every correction for the other invoices of its order.
- **No decision while a check is waiting:** hold and reject are refused (409) while a check of any document of the order is waiting or running. If the last check failed, they are refused until it is tried again.

**Clear, approve, hold, reject (28 Dec).**
- **Cleared:** only what matches. The amount is the invoice's grand total. No reason is needed.
- **Approve as invoiced** and **approve with an adjustment:** only what doesn't match, by a Finance Manager. The first needs a reason. For the second, the manager types the amount (more than 0, at most the grand total), picks a reason code and writes what it is based on. Mizan may show a "Proposed, not a payable amount" difference beside it, and never fills in or saves that amount.
- **Must be checked first** *(assumption)*: nobody can approve an invoice while one of its **own** critical fields (§3, in the header, on a line or in another charge) is missing or not certain. An uncertain number hides a duplicate, and an uncertain total would be paid. Someone checks it on the document, and another person then approves. A field that a person has marked "not printed" counts as checked; number, date and grand total can't be marked so. Uncertain values on the order or a receipt, and an unreadable page, can still be approved with a reason, because the Finance Manager sees them on the result.
- **An invoice from which no line was read** can't be approved either, with either approval (409 `must_be_checked`; owner, 29 Dec). Its quantities would never count on the order, so the same goods could be billed and paid again. What helps: reject it and upload a better copy. A line can't be added by hand, and Mizan reads a document again only if reading it failed. Hold and reject stay possible.
- **Must be solved first** *(assumption)*: an invoice with `DUPLICATE_HARD`, whatever its outcome is, what is on `HOLD` because no order was found, and an invoice of an unconfirmed vendor can't be approved. An invoice without a grand total above 0 can't be cleared or approved.
- **Only a hold can be followed by another decision.** An invoice that a Finance Manager has put on hold can only be cleared by a Finance Manager *(assumption)*.
- **A cleared or approved invoice always counts**, whatever its date: for the quantity on its order and as the other one of a duplicate. It keeps the result that it was decided on.
- **The screen asks once** before a clear, an approval or a reject, because these are final. It names the amount and the vendor, and for an adjustment also the invoice's total.
- **Mizan looks again before it saves.** If anything the result was based on has changed, or there is a new duplicate, the decision is refused (409) and the invoice is checked again. After a final decision, the other invoices that it matters to are checked again, also after a reject.

**Who may not decide: separation of duties (28 Dec).** This is about clearing and approving. Anyone with the role may still hold or reject, because that pays nothing *(assumption)*.
- **Whoever corrected or confirmed a critical field** (the trust gate's list, §3) of the invoice, or of its order or receipts *(assumption)*. Confirming counts the same, because it also makes an untrusted value trusted *(assumption)*.
- **A match that rests on a changed value:** if another important value counts now than the one that was read, an AP Executive can't clear the invoice. A Finance Manager who didn't make the change must *(assumption)*. Important are the critical fields, item code, goods or service, and every other value that a rule compares: buyer's GSTIN, GST rates and taxes, place of supply, currency, unit, discount and round-off. This covers the invoice, its order, its receipts and the earlier invoices. Mizan doesn't work out whether the invoice would also match without the change. A value that was put back isn't changed.
- **The first invoice of a new vendor** is decided by someone other than the person who confirmed that vendor *(assumption: a fake vendor is a common fraud)*. It is the first until one invoice of that vendor has been cleared or approved.
- **A blank page in a scan:** a page that nobody can read keeps its document in review, because a row on it could be missing. A Finance Manager who has looked at its picture can mark it as blank, which can't be undone. Not a page with readable text, not a document without any readable page, and not after an invoice that uses it is cleared or approved. The same person may still clear or approve the invoice *(assumption: an empty page changes no value)*.
- The refusal says why and who can do it instead. The rules are only in `mizan/decisions.py`; the screen asks the server.

**Open questions for a real accounts payable person:**
- Is it right that the critical fields of the order and the receipts count too, and that a match after a changed value needs a Finance Manager?
- May a Finance Manager who corrected an invoice reject it alone?

Procurement and warehouse act **outside Mizan** (in Tally). In Mizan they appear as the "waiting on" party on a case, not as logged-in users.

## 7. Expected outcomes in the test dataset (E3)
Each case stores two expected outcomes: `gold`, from perfect input values, and `e2e`, what the real file should give. They can differ: a scan with an unreadable critical field can be `MATCHED` in `gold` and `NEEDS_REVIEW` in `e2e`.
