# Data cleaning and normalisation

What is done to the test data, and what is deliberately left alone. Sources: [`SOURCES.md`](SOURCES.md). Edge cases: [`docs/edge-cases.md`](../docs/edge-cases.md).

## Nothing was cleaned
All documents are synthetic, printed by `data/generators/`. No real or downloaded document is in the dataset, so nothing had to be anonymised, repaired or removed. The mess is added on purpose and labelled: every case set lists its edge cases in `eval/datasets/ap_cases/manifest.json`.

## How the gold values are written
Each document has a `*.gold.json` with the value of every field, the text as printed (`raw_text`) and its page.

| Field | Gold value | Example |
|---|---|---|
| Money | String with 2 decimals, without currency mark or grouping | `Rs. 1,23,456.50` → `"123456.50"` |
| Quantity, tax rate | String, as printed without `%` | `18%` → `"18"` |
| Date | ISO | `23.07.26` → `"2026-07-23"` |
| State | GST state code | `Punjab (03)` → `"03"` |
| Currency | ISO code | `₹` → `"INR"` |
| Names, numbers, codes, GSTIN | Exactly as printed, never corrected | `KSW/0457` stays `KSW/0457` |

Money and quantities are never JSON numbers, so no float can enter.

## What is not cleaned
- **Not printed:** `null` with the reason `not_present`. Nothing is filled in from the purchase order or from other fields.
- **Ambiguous:** `null` with the reason `ambiguous`, and the printed text is kept. This applies to a date such as `08/09/2026` with no other date on the invoice, and to an amount such as `20.060,00`.
- **Wrong on purpose:** a wrong total or a GSTIN with a wrong character is kept as printed. The expected outcome says what is wrong.

## Exclusions
- DOC-02 to DOC-05 (scans, a rotated page and photos) are not in the dataset yet. They are added on Day 4.
- Edge cases marked UT or RQ in the catalogue are not part of this dataset.

## How it is checked
`backend/tests/test_dataset.py`, on every push:
- every gold value is on the page it names;
- the printed numbers contain the stated problem and no other, for each case set alone and with all 70 loaded together;
- running the generator again gives the same text, labels and page counts, and the committed files match their sha256.

The expected outcomes are written by hand in `data/generators/cases_dev.py` and `cases_eval.py`, not calculated.
