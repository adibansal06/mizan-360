/** Made-up API answers for the tests. The types keep them in step with the API. */
import type { components } from "./api/schema";

type Schemas = components["schemas"];

const LISTED: Schemas["DocumentOut"] = {
  id: "inv-1",
  doc_type: "invoice",
  status: "extracted",
  failure_reason: null,
  file_name: "invoice.pdf",
  page_count: 2,
  document_number: "UB-7724",
  vendor_name: "Udaharan Bearings",
  detected_type: "invoice",
  type_mismatch: false,
  created_at: "2026-12-27T04:30:00Z",
};

export const listed = (
  changes: Partial<Schemas["ListedDocument"]> = {},
): Schemas["ListedDocument"] => ({ ...LISTED, outcome: "NEEDS_REVIEW", decision: null, ...changes });

export function field(
  name: string,
  value: string | null,
  changes: Partial<Schemas["FieldOut"]> = {},
): Schemas["FieldOut"] {
  return {
    name,
    raw_text: value,
    value,
    confidence: value === null ? "missing" : "verified",
    problem: value === null ? "not_present" : null,
    needs_check: false,
    page: value === null ? null : 1,
    evidence: value,
    correction: null,
    ...changes,
  };
}

export const cell = (value: string | null, changes: Partial<Schemas["ValueOut"]> = {}) => {
  const { raw_text, confidence, problem, needs_check, correction } = field("", value);
  return { raw_text, value, confidence, problem, needs_check, correction, ...changes };
};

export const document_ = (
  changes: Partial<Schemas["DocumentDetail"]> = {},
): Schemas["DocumentDetail"] => ({
  ...LISTED,
  fields: [field("document_number", "UB-7724"), field("currency", "INR")],
  lines: [],
  unreadable_pages: [],
  blank_pages: [],
  scanned_pages: [],
  check_status: "done",
  version: 4,
  ...changes,
});

export const vendor = (changes: Partial<Schemas["VendorOut"]> = {}): Schemas["VendorOut"] => ({
  id: "v-1",
  name: "Udaharan Bearings Pvt. Ltd.",
  status: "confirmed",
  gstins: ["06ZQDCU0000D1ZN"],
  pan: "ZQDCU0000D",
  confirmed_by: "Ravi Manager",
  confirmed_at: "2026-12-27T04:31:00Z",
  ...changes,
});

/** Linked by its GSTIN to a confirmed vendor. */
export const linked = (
  changes: Partial<Schemas["DocumentVendorOut"]> = {},
): Schemas["DocumentVendorOut"] => ({
  status: "confirmed",
  vendor: vendor(),
  linked_via: "gstin",
  linked_by: null,
  linked_at: "2026-12-27T04:31:00Z",
  printed_name: "Udaharan Bearings",
  printed_gstin: "06ZQDCU0000D1ZN",
  usable_gstin: "06ZQDCU0000D1ZN",
  gstin_on_page: true,
  gstin_to_add: "06ZQDCU0000D1ZN",
  suggestions: [],
  to_confirm: null,
  look_alikes: [],
  can_link: false,
  ...changes,
});

/** Not read, or not yet: nothing is known about what it says. */
export const unread = (changes: Partial<Schemas["DocumentDetail"]>) =>
  document_({
    document_number: null,
    vendor_name: null,
    detected_type: null,
    fields: [],
    check_status: null,
    ...changes,
  });

export const reason = (
  sentence: string,
  changes: Partial<Schemas["ReasonOut"]> = {},
): Schemas["ReasonOut"] => ({
  outcome: "MISMATCH",
  rule: "QTY_VS_RECEIVED",
  code: null,
  line: 1,
  sentence,
  difference: null,
  limits: {},
  other_invoice: null,
  ...changes,
});

export const sync = (changes: Partial<Schemas["SyncOut"]> = {}): Schemas["SyncOut"] => ({
  status: "queued",
  reason: null,
  attempt: 1,
  conflicts: [],
  written_at: null,
  ...changes,
});

export const run = (changes: Partial<Schemas["RunOut"]> = {}): Schemas["RunOut"] => ({
  id: "run-1",
  run_no: 1,
  outcome: "MISMATCH",
  policy_version: 3,
  limits: { price_pct: "1", price_abs: "50.00", qty_tol: "0" },
  not_checked: ["TOTALS", "DUPLICATE_HARD"],
  currency: "INR",
  order: { document_id: "po-1", number: "NIS-PO-2318" },
  reasons: [reason("Line 1: 120 invoiced, but only 100 accepted.")],
  lines: [
    {
      line: 1,
      item_code: "BR-6205",
      description: "Ball bearing",
      unit: "NOS",
      po_line: "1",
      mode: "three_way",
      outcome: "MISMATCH",
      ordered: "120.0000",
      accepted: "100.0000",
      invoiced: "120.0000",
      invoiced_before: "0",
      order_price: "8500.0000",
      invoice_price: "8500.0000",
      receipts: [{ document_id: "grn-1", number: "GRN-5" }],
    },
  ],
  created_at: "2026-12-27T04:31:00Z",
  ...changes,
});

const DECISIONS = [
  "cleared", "approve_as_invoiced", "approve_with_adjustment", "hold", "reject",
] as const;

export const refusal = (code: string, why: string) => ({ code, why });

/** These are allowed, and the others are refused. */
export const options = (
  ...allowed: (typeof DECISIONS)[number][]
): Schemas["OptionOut"][] =>
  DECISIONS.map((decision) => ({
    decision,
    refusal: allowed.includes(decision) ? null : refusal("not_matched", "Not for this invoice"),
  }));

export const result = (changes: Partial<Schemas["ResultOut"]> = {}): Schemas["ResultOut"] => ({
  run: run(),
  case: {
    status: "open",
    closed_because: null,
    created_at: "2026-12-27T04:31:00Z",
    updated_at: "2026-12-27T04:31:00Z",
  },
  decisions: [],
  by_people: [],
  options: options("approve_as_invoiced", "approve_with_adjustment", "hold", "reject"),
  proposed_difference: null,
  sync: null,
  ...changes,
});

export const decision = (
  changes: Partial<Schemas["DecisionOut"]> = {},
): Schemas["DecisionOut"] => ({
  id: "d-1",
  decision: "hold",
  reason: "Asked the vendor",
  approved_amount: null,
  invoice_total: null,
  reason_code: null,
  basis: null,
  run_id: "run-1",
  decided_by: "Ravi Manager",
  created_at: "2026-12-27T05:00:00Z",
  ...changes,
});
