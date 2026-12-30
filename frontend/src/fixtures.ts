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
): Schemas["ListedDocument"] => ({
  ...LISTED,
  vendor: LISTED.vendor_name,
  order_number: null,
  total: null,
  currency: null,
  outcome: "NEEDS_REVIEW",
  decision: null,
  step: "decide",
  acts: "finance_manager",
  problem: null,
  ...changes,
});

const STEPS: [Schemas["Step"], Schemas["Acts"]][] = [
  ["check_values", "ap_executive"],
  ["clear", "ap_executive"],
  ["missing_document", "ap_executive"],
  ["unread", "ap_executive"],
  ["decide", "finance_manager"],
  ["confirm_vendor", "finance_manager"],
  ["on_hold", "finance_manager"],
  ["supplier", "supplier"],
  ["reading", "nobody"],
  ["decided", "nobody"],
];
export const steps = (counts: Partial<Record<Schemas["Step"], number>> = {}) =>
  STEPS.map(([step, acts]) => ({ step, acts, count: counts[step] ?? 0 }));

export const counts = (changes: Partial<Schemas["CountsOut"]> = {}): Schemas["CountsOut"] => ({
  all: 9,
  types: [
    { doc_type: "invoice", count: 4 },
    { doc_type: "purchase_order", count: 3 },
    { doc_type: "goods_receipt", count: 2 },
  ],
  steps: steps(),
  ...changes,
});

export const home = (changes: Partial<Schemas["HomeOut"]> = {}): Schemas["HomeOut"] => ({
  total: 0,
  steps: steps(),
  problems: [],
  oldest: [],
  stopped: { count: 0, totals: [], without_total: 0 },
  sheet: null,
  failed: [],
  ...changes,
});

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
  turned_pages: [],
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
  next_step: { step: "decide", acts: "finance_manager" },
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

const claim = (text: string, ...ids: string[]) => ({ text, ids });

const value = (
  id: string,
  changes: Partial<Schemas["Value"]> = {},
): Schemas["Value"] => ({
  id,
  about: ["R1"],
  document_id: "inv-1",
  document_type: "invoice",
  number: "UB-7724",
  page: 1,
  line: 1,
  line_kind: "line",
  name: "qty",
  kind: "quantity",
  text: "120",
  value: "120",
  currency: "INR",
  is_certain: true,
  changed_by_person: false,
  ...changes,
});

export const contact = { id: "c-1", email: "accounts@udaharan.example" };

const about: Schemas["About"] = {
  vendor: "Udaharan Bearings Pvt. Ltd.", invoice: "UB-7724", order: "NIS-PO-2318",
  receipts: ["GRN-778"],
  problems: [
    {
      rule: "QTY_VS_RECEIVED", line: 1, topic: "quantity", item: "Ball bearing 6204",
      rows: [
        { label: "Quantity on this invoice", value: "120" },
        { label: "Quantity accepted on goods receipt GRN-778", value: "100" },
      ],
    },
  ],
};

export const email = (changes: Partial<Schemas["EmailOut"]> = {}): Schemas["EmailOut"] => ({
  id: "e-1", run_id: "run-1", out_of_date: false, reference: "MZ-7F3K2", state: "draft", version: 2,
  request: "corrected_invoice", recipient: contact, subject: "Invoice UB-7724: quantity (MZ-7F3K2)",
  text: "Could you please send us a corrected invoice?", written_by: "ai", template_because: null,
  numbers_not_in_case: [],
  preview: {
    recipient: contact.email, subject: "Invoice UB-7724: quantity (MZ-7F3K2)",
    body: "Dear Udaharan team,\n\nCould you please send us a corrected invoice?\n\nKind regards,\nRavi Manager\n",
    sha256: "a".repeat(64),
  },
  error: null, cannot_send: null, sent_before: false, settle_first: false,
  created_by: "Ravi Manager",
  created_at: "2026-12-29T10:00:00Z", confirmed_by: null, confirmed_at: null, sent_by: null,
  sent_at: null,
  ...changes,
});

export const emails = (changes: Partial<Schemas["EmailsOut"]> = {}): Schemas["EmailsOut"] => ({
  run_id: "run-1", about, cannot_write: null, proposed_request: "corrected_invoice", ask_first: [],
  before: ["count_confirmed"], recipients: [contact], emails: [],
  ...changes,
});

/** An explanation that came back whole. */
export const investigation = (
  changes: Partial<Schemas["InvestigationOut"]> = {},
): Schemas["InvestigationOut"] => ({
  id: "i-1",
  run_id: "run-1",
  state: "done",
  error: null,
  out_of_date: false,
  evidence: {
    reasons: [
      {
        id: "R1", outcome: "MISMATCH", rule: "QTY_VS_RECEIVED", code: null, line: 1,
        sentence: "Line 1: 20 more than accepted.", difference: "20", limits: { qty_tol: "0" },
      },
    ],
    values: [
      value("E1", { changed_by_person: true, text: "210" }),
      value("E2", {
        document_id: "grn-1", document_type: "goods_receipt", number: "GRN-778", page: 2,
        name: "accepted_qty", text: "100", value: "100",
      }),
    ],
    policies: [
      {
        id: "P1", about: ["R1"], policy_id: "pol-2", title: "Matching Policy", version: 2, page: 2,
        heading: "5. Quantity and partial deliveries", text: "Only the accepted quantity.",
        for_vendor: false,
      },
    ],
    missing: [{ code: "receipt", text: "The goods receipt for line 3" }],
    keyword_only: false,
  },
  answer: {
    facts: [claim("The invoice bills 120, but 100 were accepted.", "R1", "E1", "E2", "P1")],
    interpretation: [claim("The rest may come later.", "R1")],
    conflicts: [],
    unknowns: ["Whether the other goods were sent."],
    actions: ["ask_warehouse", "ask_supplier_credit_note"],
    left_out: [
      {
        part: "facts", text: "The order allows 500.", ids: ["R1"],
        because: [{ code: "number_not_found", detail: "500" }],
      },
    ],
  },
  model: "a-model",
  prompt_version: "investigation/v1-12345678",
  asked_by: "Asha Clerk",
  asked_at: "2026-12-29T10:00:00Z",
  finished_at: "2026-12-29T10:00:05Z",
  ...changes,
});
