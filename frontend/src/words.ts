/** The API's fixed codes in plain words. A `Record` makes the build fail if a code is missing. */
import type { components } from "./api/schema";
import type { Tone } from "./components/ui";

type Schemas = components["schemas"];
type Words = { label: string; tone: Tone };

export const ROLE: Record<Schemas["Role"], string> = {
  clerk: "AP Executive",
  manager: "Finance Manager",
  admin: "Admin",
};

export const TYPE: Record<Schemas["DocumentType"], string> = {
  invoice: "Invoice",
  purchase_order: "Purchase order",
  goods_receipt: "Goods receipt",
  credit_note: "Credit note",
};

/** The types Mizan can read so far. */
export const READABLE = ["invoice", "purchase_order", "goods_receipt"] as const;

export const A_TYPE: Record<Schemas["DetectedType"], string> = {
  invoice: "an invoice",
  purchase_order: "a purchase order",
  goods_receipt: "a goods receipt",
  credit_note: "a credit note",
  other: "something else",
};

export const STATUS: Record<Schemas["DocumentStatus"], Words> = {
  uploaded: { label: "Waiting to be read", tone: "blue" },
  processing: { label: "Being read", tone: "blue" },
  extracted: { label: "Read", tone: "green" },
  needs_review: { label: "Values to check", tone: "amber" },
  failed: { label: "Couldn't be read", tone: "red" },
};

// ---- Who acts next (mizan.metrics) ----

export const ACTS: Record<Schemas["Acts"], string> = {
  ap_executive: ROLE.clerk,
  finance_manager: ROLE.manager,
  supplier: "Supplier",
  nobody: "No action needed",
};

/** `one` and `many` go after "1 invoice" and "9 invoices". */
export const STEP: Record<Schemas["Step"], Words & { one: string; many: string }> = {
  check_values: { label: "Values to check", tone: "amber", one: "has a value to check", many: "have a value to check" },
  clear: { label: "Ready to clear", tone: "green", one: "is ready to clear", many: "are ready to clear" },
  missing_document: { label: "Order or receipt missing", tone: "grey", one: "has no order or receipt yet", many: "have no order or receipt yet" },
  unread: { label: "Couldn't be read", tone: "red", one: "couldn't be read", many: "couldn't be read" },
  decide: { label: "Needs a decision", tone: "red", one: "needs a decision", many: "need a decision" },
  confirm_vendor: { label: "Vendor to confirm", tone: "amber", one: "is from a vendor to confirm", many: "are from a vendor to confirm" },
  on_hold: { label: "On hold", tone: "grey", one: "is on hold", many: "are on hold" },
  supplier: { label: "Waiting for an answer", tone: "blue", one: "waits for the supplier", many: "wait for the supplier" },
  reading: { label: "Being read", tone: "blue", one: "is being read", many: "are being read" },
  decided: { label: "Decided", tone: "grey", one: "is decided", many: "are decided" },
};

/** Who acts next, as a sentence at the top of an invoice. */
export const NEXT: Record<Schemas["Step"], string> = {
  check_values: "An AP Executive must check it on the document.",
  clear: "An AP Executive can clear it.",
  missing_document: "An AP Executive must find the missing order or receipt.",
  unread: "An AP Executive must try it again, or upload a better copy.",
  decide: "Needs a Finance Manager's decision.",
  confirm_vendor: "A Finance Manager must confirm the vendor.",
  on_hold: "It is on hold until a Finance Manager decides.",
  supplier: "Waits for the supplier's answer.",
  reading: "Nobody has to do anything yet.",
  decided: "Nobody has to do anything any more.",
};

/** After the name of a person, "Mizan" or "Another program". */
export const HISTORY: Record<Schemas["HistoryAction"], string> = {
  document_uploaded: "uploaded the document",
  document_retried: "had the document read again",
  document_check_retried: "had it compared again",
  document_type_chosen: "chose which type of document it is",
  document_fields_corrected: "corrected or confirmed values",
  document_page_marked_blank: "marked a page as blank",
  document_vendor_unlinked: "removed the link to the vendor",
  document_vendor_linked: "linked it to a vendor",
  vendor_confirmed: "confirmed the vendor",
  case_closed: "closed the case, because the invoice matches now",
  case_opened_again: "opened the case again, because the invoice no longer matches",
  investigation_asked: "asked the AI for an explanation",
  email_drafted: "asked for a draft of an email to the vendor",
  email_confirmed: "confirmed the email to the vendor",
  email_send_requested: "asked to send the email",
  email_sent: "sent the email",
  email_failed: "couldn't send the email",
  email_unknown: "isn't sure whether the email was sent",
  email_settled_as_sent: "said that the email was sent",
  email_settled_as_not_sent: "said that the email wasn't sent",
  invoice_cleared: "cleared the invoice",
  invoice_approve_as_invoiced: "approved the invoice as invoiced",
  invoice_approve_with_adjustment: "approved another amount",
  invoice_hold: "put the invoice on hold",
  invoice_reject: "rejected the invoice",
  tracker_written: "wrote the decision to the Google Sheet",
  tracker_conflict_resolved: "chose what stands in the Google Sheet",
};

/** What stops an invoice. */
export const STOPS: Record<Schemas["StoppedBy"], string> = {
  value: "A value must be checked",
  billed_above_accepted: "Billed more than accepted",
  billed_above_ordered: "Billed more than ordered",
  price: "Price differs from the order",
  no_receipt: "No goods receipt yet",
  no_order: "No order found",
  new_vendor: "New vendor, not confirmed",
  gst_rate: "GST rate differs from the order",
  gst: "GST must be checked",
  duplicate: "Possible duplicate",
  sums: "The sums don't add up",
  extra_charge: "A charge that isn't on the order",
  line: "A line doesn't fit the order",
  document_type: "Which type of document is it?",
  other: "Other",
};

export const SHEET: Record<Schemas["Sheet"], string> = {
  needs_choice: "Conflicts in the Google Sheet",
  not_written: "Decisions not written to the Google Sheet yet",
};

export const VENDOR_STATUS: Record<Schemas["LinkStatus"], Words> = {
  confirmed: { label: "Confirmed", tone: "green" },
  not_confirmed: { label: "Not confirmed", tone: "amber" },
  suggested: { label: "Suggested", tone: "amber" },
  none: { label: "No vendor", tone: "grey" },
};

export const BECAUSE: Record<Schemas["Because"], string> = {
  same_pan: "Same company, new GST registration: the PAN inside the GSTIN is the same.",
  similar_name: "Similar name. A name proves nothing, so compare the details.",
};

export const CORRECTED: Record<Schemas["CorrectionAction"], Words> = {
  confirm: { label: "Confirmed by a person", tone: "green" },
  correct: { label: "Corrected", tone: "blue" },
  not_printed: { label: "Not printed, says a person", tone: "blue" },
};

/** What a case was waiting for, when it closed by itself. */
export const WAITED_FOR: Record<string, string> = {
  vendor_unconfirmed: "the vendor wasn't confirmed",
  checks_not_built: "Mizan couldn't do every check yet",
};

/** Why the result names a value that rests on a person's word. */
export const MARK: Record<Schemas["Mark"], Words> = {
  changed: { label: "Changed by a person", tone: "amber" },
  not_printed: { label: "Not printed, says a person", tone: "amber" },
  not_on_page: { label: "Not found on the page", tone: "amber" },
  made_a_service: { label: "Service, so no goods receipt is needed", tone: "amber" },
};

type Failure = { words: string; next?: string; retry: boolean };
const UNREAD: Failure = {
  words: "Couldn't read this automatically. Your file is safe.",
  retry: true,
};
/** PRODUCT_REQUIREMENTS G8. The same words after "This scan" and after "Page 2". */
export const CANT_BE_READ = "can't be read. It may be blurred or damaged. Upload a clearer copy.";
export const FAILURE: Record<Schemas["FailureReason"], Failure> = {
  ai_unavailable: { ...UNREAD, next: "The AI service didn't answer." },
  schema: { ...UNREAD, next: "The AI's answer couldn't be used, so nothing from it was saved." },
  budget_exceeded: {
    words: "AI budget reached. Your file is safe.",
    next: "Matching, decisions and existing results still work.",
    retry: true,
  },
  ai_not_configured: {
    words: "AI reading isn't set up yet. Your file is safe.",
    next: "Ask your admin to set it up, then try again.",
    retry: true,
  },
  worker_crashed: { words: "Reading stopped before it was finished. Your file is safe.", retry: true },
  internal_error: { words: "Something went wrong on our side. Your file is safe.", retry: true },
  scan_failed: {
    words: "Reading this scan took too long or stopped. Your file is safe.",
    next: "Try again, or upload a clearer copy.",
    retry: true,
  },
  no_text_layer: {
    words: "This scan was uploaded before Mizan could read scans. Your file is safe.",
    next: "Mizan can read scans now, so try again.",
    retry: true,
  },
  // Trying again wouldn't help with these two.
  unreadable_scan: { words: `This scan ${CANT_BE_READ}`, retry: false },
  damaged_file: { words: "This file is damaged. Upload a fresh copy.", retry: false },
};

export const OUTCOME: Record<Schemas["Outcome"], Words> = {
  MATCHED: { label: "Matched, ready to clear", tone: "green" },
  MATCHED_WITHIN_TOLERANCE: { label: "Matched within the limits, ready to clear", tone: "green" },
  NEEDS_REVIEW: { label: "Needs review", tone: "amber" },
  INCOMPLETE: { label: "Incomplete", tone: "amber" },
  MISMATCH: { label: "Mismatch", tone: "red" },
  HOLD: { label: "Hold", tone: "grey" },
};

/** What a person has decided. Never green like "ready to clear": the two must not be mixed up. */
export const DECISION: Record<Schemas["Decision"], Words> = {
  cleared: { label: "Cleared", tone: "done" },
  approve_as_invoiced: { label: "Approved as invoiced", tone: "done" },
  approve_with_adjustment: { label: "Approved with an adjustment", tone: "done" },
  hold: { label: "On hold", tone: "grey" },
  reject: { label: "Rejected", tone: "red" },
};
/** The same as a choice. */
export const CHOICE: Record<Schemas["Decision"], string> = {
  cleared: "Clear",
  approve_as_invoiced: "Approve as invoiced",
  approve_with_adjustment: "Approve another amount",
  hold: "Hold",
  reject: "Reject",
};
export const isFinal = (decision: Schemas["Decision"] | null | undefined) =>
  !!decision && decision !== "hold";

/** After a final decision nothing is "ready to clear" any more. */
export function outcomeWords(
  outcome: Schemas["Outcome"],
  decision: Schemas["Decision"] | null | undefined,
): Words {
  if (!isFinal(decision)) return OUTCOME[outcome];
  if (outcome === "MATCHED") return { label: "Matched", tone: "grey" };
  if (outcome === "MATCHED_WITHIN_TOLERANCE") {
    return { label: "Matched within the limits", tone: "grey" };
  }
  return OUTCOME[outcome];
}

/** Why another amount than the invoice's is approved. */
export const REASON_CODE: Record<Schemas["ReasonCode"], string> = {
  qty_short_received: "Less was received than invoiced",
  price_above_po: "The price is above the order's",
  awaiting_credit_note: "Waiting for a credit note",
  other: "Something else",
};

/** One line can agree while its invoice isn't ready to clear, so a line never says "Matched". */
export const LINE_OUTCOME: Record<Schemas["Outcome"], Words> = {
  ...OUTCOME,
  MATCHED: { label: "Agrees", tone: "green" },
  MATCHED_WITHIN_TOLERANCE: { label: "Agrees within the limits", tone: "green" },
};

const RULE: Record<string, string> = {
  PRICE_VARIANCE: "prices against the order",
  QTY_VS_RECEIVED: "quantities against the goods receipts",
  QTY_VS_ORDERED: "quantities against the order",
  LINE_ARITHMETIC: "quantity times price on each line",
  TOTALS: "totals",
  EXTRA_CHARGE: "extra charges such as freight",
  GST_RATE: "GST rates",
  GST_HEAD: "the right kind of GST (CGST and SGST, or IGST)",
  GSTIN_VALID: "the supplier's GSTIN",
  BUYER: "that the buyer is the company of the order",
  VENDOR_CONSISTENCY: "the same vendor on every document",
  CURRENCY: "currency",
  UNIT: "units",
  DUPLICATE_HARD: "the same invoice sent twice",
  DUPLICATE_SOFT: "possible duplicates",
};
export const ruleWords = (rule: string) => RULE[rule] ?? "another check";

const PROBLEM: Record<string, string> = {
  not_present: "Not found on the document.",
  illegible: "Printed, but it couldn't be read.",
  evidence_not_found: "This couldn't be confirmed on the page.",
  no_such_page: "It names a page that this document doesn't have.",
  page_unreadable: "The page couldn't be read, so this isn't verified.",
  wrong_row: "On the page this belongs to another row.",
  wrong_column: "On the page this stands in another column.",
  may_be_incomplete: "This may be incomplete. More is printed in the same place.",
  holds_another_cell: "This also contains the item code or the HSN code.",
  ambiguous_amount: "This amount could be read in two ways.",
  invalid_amount: "This isn't a valid amount.",
  invalid_quantity: "This isn't a valid quantity.",
  invalid_rate: "This isn't a valid rate.",
  ambiguous_date: "This date could be read in two ways.",
  invalid_date: "This isn't a valid date.",
  invalid_gstin: "This isn't a valid GSTIN.",
  unknown_currency: "This currency isn't known.",
  no_state_code: "No state code was found.",
  not_printed: "A person says that this isn't printed.",
  // Why a correction was refused.
  same_value: "This is already the value. If it is right, confirm it.",
  value_required: "Write the value first.",
  value_not_expected: "A value can only be given to correct something.",
  reason_required: "Write a reason first.",
  no_such_field: "This document has no such value.",
  nothing_to_confirm: "There is no certain value to confirm. Correct it.",
  must_be_printed: "This is always printed, so it can only be corrected.",
  twice: "This value was changed twice at once.",
  unknown_supply: "It isn't clear whether this is goods or a service.",
};
export const problemWords = (problem: string | null) =>
  PROBLEM[problem ?? ""] ?? "This couldn't be verified.";

// ---- Ask Mizan ----

/** Why a question has no answer. */
export const ASK_ERROR: Record<Schemas["AskError"], { title: string; what: string }> = {
  ai_unavailable: {
    title: "The AI didn't answer",
    what: "It may be busy, or not reachable. Everything else in Mizan works.",
  },
  ai_not_configured: {
    title: "The AI isn't set up yet",
    what: "Or its key was refused. Ask your admin. Everything else in Mizan works.",
  },
  budget_exceeded: {
    title: "The AI budget is used up",
    what: "Of this question, or of the day. Ask for less at once, or try again tomorrow.",
  },
  daily_questions_used: {
    title: "Today's questions are used up",
    what: "You can ask again tomorrow. Documents are still read and compared.",
  },
  took_too_long: {
    title: "This took too long",
    what: "Try again, or ask for less at once.",
  },
  worker_crashed: {
    title: "Mizan stopped before the answer was ready",
    what: "Nothing was changed. Try again.",
  },
  internal_error: { title: "Something went wrong on our side", what: "Nothing was changed." },
};

/** What Mizan can't do, and what the person can do instead. */
export const CANNOT: Record<Schemas["Cannot"], { title: string; what: string }> = {
  read_only: {
    title: "I can't decide that for you.",
    what: "Open an invoice to look at it and decide yourself.",
  },
  not_about_mizan: {
    title: "I can only help with your invoices, vendors and policies.",
    what: "Ask about those, or how to do something in Mizan.",
  },
  no_tool_for_this: {
    title: "I can't find this.",
    what: "I can look for invoices, count them, list vendors, search the policies and show how something is done.",
  },
};

/** "Held by Meera Shah" */
export const DECIDED_BY: Record<Schemas["Decision"], string> = {
  cleared: "Cleared by",
  approve_as_invoiced: "Approved as invoiced by",
  approve_with_adjustment: "Approved with an adjustment by",
  hold: "Held by",
  reject: "Rejected by",
};

// ---- The AI's explanation ----

/** After "AI explanation unavailable". */
export const EXPLANATION_FAILURE: Record<Schemas["ExplanationError"], string> = {
  ai_unavailable: "The AI service didn't answer.",
  ai_not_configured: "The AI isn't set up yet, or its key was refused. Ask your admin.",
  budget_exceeded: "AI budget reached.",
  schema: "The AI's answer couldn't be used, so nothing from it is shown.",
  result_changed: "The documents have changed since this result.",
  worker_crashed: "It stopped before it was finished.",
  internal_error: "Something went wrong on our side.",
};

/** What a person could do next. None of them decides about the invoice. */
export const ACTION: Record<Schemas["Action"], string> = {
  ask_supplier_corrected_invoice: "Ask the supplier for a corrected invoice",
  ask_supplier_credit_note: "Ask the supplier for a credit note",
  ask_supplier_to_explain: "Ask the supplier to explain it",
  wait_for_receipt: "Wait for the goods receipt",
  ask_warehouse: "Ask the warehouse what arrived",
  ask_procurement: "Ask procurement about the order or the price",
  ask_finance_manager: "Ask the Finance Manager",
  check_value_on_document: "Check the value on the document, and confirm or correct it",
  confirm_vendor: "Have the vendor confirmed",
};

export const LEFT_OUT: Record<Schemas["LeftOutBecause"]["code"], string> = {
  no_source: "It names no evidence",
  no_such_source: "It names evidence that doesn't exist",
  number_not_found: "This doesn't stand in the evidence it names",
  number_in_words: "A number written as a word can't be checked",
  quote_not_found: "These quoted words don't stand in the evidence it names",
  says_approved: "It speaks of approving, rejecting or paying. Only a person decides that",
  other_digits: "It has digits or number signs other than 0 to 9",
  not_english: "It isn't in English, so it can't be checked",
};

// ---- The email to the vendor ----

export const REQUEST: Record<Schemas["Request"], string> = {
  explain: "Ask for an explanation",
  corrected_invoice: "Ask for a corrected invoice",
  credit_note: "Ask for a credit note",
};

/** What the supplier can't solve, and who can. */
export const ASK_FIRST: Record<Schemas["AskFirst"], string> = {
  confirm_vendor: "The Finance Manager: is this vendor real? Nobody has confirmed it yet.",
  find_order: "Procurement: which purchase order is this invoice for?",
  find_receipt: "The warehouse: did the goods arrive, and where is the goods receipt?",
  check_vendor_of_order:
    "Procurement: why does the order name another vendor? Don't write to either of them yet.",
  check_document: "Yourself: check the uncertain values on the documents, and correct them.",
  check_lines: "Procurement: which line of the order does each line of the invoice belong to?",
};

/** In place of `confirm_vendor` while the invoice has no vendor. */
export const ASK_WHICH_VENDOR = "Which vendor is this? The invoice isn't linked to one yet.";

export const BEFORE: Record<Schemas["Before"], string> = {
  count_confirmed: "Has the warehouse confirmed its count?",
  agreed_later: "Has procurement agreed to this price or charge after the order?",
};

export const TEMPLATE_BECAUSE: Record<Schemas["TemplateBecause"], string> = {
  ai_unavailable: "the AI service didn't answer",
  ai_not_configured: "the AI isn't set up",
  budget_exceeded: "the AI budget is used up",
  check_failed: "the AI's text didn't pass the check",
};

/** Why an email can't go, wasn't sent, or may have been sent. */
export const EMAIL_ERROR: Record<Schemas["EmailError"], string> = {
  out_of_date: "This result is out of date. Look at the newest one first.",
  decided_and_changed:
    "This invoice was already decided, and something has changed since. Mizan can't write this email: contact the supplier yourself.",
  address_removed: "The address was removed from the vendor. Choose another one.",
  address_not_allowed:
    "This installation isn't allowed to send to this address. An admin can add it to the list of allowed addresses on the server.",
  google_not_connected: "Google isn't connected. An admin can connect it on the Integrations page.",
  no_gmail_permission:
    "Google gave no permission to send emails. An admin has to connect Google again and leave every box ticked.",
  google_unavailable: "Google didn't answer. Try again soon.",
  email_changed: "The saved email isn't the one that was confirmed. Look at it again.",
  no_connection: "Gmail couldn't be reached. Try again soon.",
  not_sent: "Somebody looked in the Sent folder, and it wasn't there.",
  no_answer: "Gmail's answer never arrived.",
  refused_by_google: "Google refused it, so it most likely wasn't sent.",
  gmail_api_disabled:
    "The Gmail API is switched off in Mizan's Google project, so it most likely wasn't sent.",
  worker_stopped: "Mizan stopped while it was sending.",
};

/** "5. Quantity" becomes "section-5", the place on the policy's page. */
export const sectionId = (heading: string) => `section-${/^\d+/.exec(heading)?.[0] ?? "other"}`;

type Kind = "text" | "printed" | "money" | "quantity" | "rate" | "date";
type Field = { label: string; kind: Kind };
const text = (label: string): Field => ({ label, kind: "text" });
const money = (label: string): Field => ({ label, kind: "money" });
const rate = (label: string): Field => ({ label, kind: "rate" });
const quantity = (label: string): Field => ({ label, kind: "quantity" });

const FIELD: Record<string, Field> = {
  vendor_name: text("Supplier"),
  vendor_gstin: text("Supplier GSTIN"),
  buyer_name: text("Buyer"),
  buyer_gstin: text("Buyer GSTIN"),
  document_number: text("Number"),
  document_date: { label: "Date", kind: "date" },
  due_date: { label: "Due date", kind: "date" },
  po_reference: text("Order number"),
  place_of_supply: { label: "Place of supply", kind: "printed" }, // the value is only a state code
  currency: text("Currency"),
  subtotal: money("Subtotal"),
  discount: money("Discount"),
  tax_total: money("Total tax"),
  grand_total: money("Grand total"),
  cgst_rate: rate("CGST rate"),
  cgst: money("CGST"),
  sgst_rate: rate("SGST rate"),
  sgst: money("SGST"),
  igst_rate: rate("IGST rate"),
  igst: money("IGST"),
  round_off: money("Round-off"),
  // In a table row. The order here is the order of the columns.
  line_no: text("No."),
  item_code: text("Item code"),
  description: text("Description"),
  goods_or_service: text("Goods or service"),
  hsn_sac: text("HSN/SAC"),
  qty: quantity("Quantity"),
  received_qty: quantity("Received"),
  rejected_qty: quantity("Rejected"),
  accepted_qty: quantity("Accepted"),
  unit: text("Unit"),
  unit_price: money("Price"),
  tax_rate: rate("Tax rate"),
  amount: money("Amount"),
};
export const fieldWords = (name: string): Field => FIELD[name] ?? text(name.replaceAll("_", " "));

/** "Order number" becomes "order number", but "GSTIN" stays. */
export const inSentence = (label: string) =>
  /^[A-Z][a-z]/.test(label) ? label[0]!.toLowerCase() + label.slice(1) : label;

/** A row's cells arrive in no useful order. */
const ORDER = Object.keys(FIELD);
export const inOrder = (names: string[]) =>
  names.toSorted((a, b) => ORDER.indexOf(a) - ORDER.indexOf(b));

// ---- Google ----

export const CONNECTION: Record<Schemas["ConnectionState"], Words> = {
  not_connected: { label: "Not connected", tone: "grey" },
  connected: { label: "Connected", tone: "green" },
  needs_reconnect: { label: "Connect again", tone: "red" },
};

/** How connecting ended: the word that the server puts in the address. */
export const CONNECTED: Record<string, Words | undefined> = {
  connected: { label: "Google is connected.", tone: "green" },
  refused: { label: "Google wasn't connected, because you didn't agree.", tone: "amber" },
  missing_permission: {
    label: "Google wasn't connected, because a permission was unticked. Connect again and leave every box ticked.",
    tone: "amber",
  },
  link_not_valid: {
    label: "This sign-in was no longer valid. Nothing was connected. Press Connect again.",
    tone: "amber",
  },
  unavailable: { label: "Google didn't answer. Nothing was connected. Try again soon.", tone: "amber" },
  bad_client: {
    label: "Google refused Mizan's own client ID or secret. Check the server's settings.",
    tone: "red",
  },
  failed: { label: "Google wasn't connected. Try again.", tone: "red" },
};

export const PERMISSION: Record<string, string | undefined> = {
  openid: "sign in with Google",
  email: "see your email address",
  "drive.file": "open the spreadsheet that you choose",
  "gmail.send": "send emails",
};

export const POLICY_STATE: Record<Schemas["PolicyState"], Words> = {
  valid: { label: "Valid", tone: "green" },
  old: { label: "Old", tone: "grey" },
  coming: { label: "Not valid yet", tone: "blue" },
};

export const FOUND_BY: Record<Schemas["Way"], Words> = {
  words: { label: "Found by words", tone: "grey" },
  meaning: { label: "Found by meaning", tone: "blue" },
  both: { label: "Found by both", tone: "green" },
};

/** How far a decision is on its way into the tracker. */
export const SYNC: Record<Schemas["SyncStatus"], Words> = {
  queued: { label: "Decision saved. Sync pending", tone: "grey" },
  written: { label: "Written to the tracker", tone: "green" },
  failed: { label: "Decision saved. Sync pending: it failed", tone: "red" },
  conflict: { label: "Decision saved. A person has changed the tracker, so choose", tone: "amber" },
  row_missing: { label: "Decision saved. Its row was deleted from the tracker", tone: "amber" },
  left_out: { label: "Decision saved, and left out of the tracker", tone: "grey" },
  paused: { label: "Decision saved. Sync pending: the tracker is paused", tone: "amber" },
  needs_reconnect: { label: "Decision saved. Sync pending: Google must be connected again", tone: "amber" },
  superseded: { label: "Replaced by a later decision", tone: "grey" },
};

export const SYNC_REASON: Record<string, string | undefined> = {
  google_unavailable: "Google didn't answer.",
  needs_reconnect: "An admin has to connect Google again, on the Integrations page.",
  layout_changed:
    "The tracker's first row has changed. An admin has to look at it and confirm, on the Integrations page.",
  tracker_unreachable:
    "Mizan can't open the tracker any more. An admin has to choose it again, on the Integrations page.",
  google_api_disabled: "The Google Sheets API is switched off in Mizan's Google project.",
  google_client_refused: "Google refused Mizan's own client ID or secret.",
  google_refused: "Google refused the change, for example because the cells are protected.",
  key_twice: "Two rows in the tracker have the same hidden key. Delete the copied row, then retry.",
  row_unclear: "More than one row fits this invoice, or its order differs. Correct the rows, then retry.",
  row_differs:
    "The row with this invoice's hidden key has another invoice number. This happens when only some columns are sorted. Undo the sorting or correct the number, then retry.",
  row_missing: "Mizan doesn't add it again without asking.",
  changed_in_tracker: "Nothing was written.",
  worker_crashed: "Mizan stopped while writing. Nothing is doubled if you retry.",
  internal_error: "Something went wrong in Mizan.",
};

// ---- Health ----

/** `who` stands inside a sentence. */
type Service = { title: string; who: string; broken: string };
export const SERVICE: Record<Schemas["ServiceName"], Service> = {
  ai: { title: "AI", who: "the AI", broken: "The AI isn't working" },
  policy_search: { title: "Policy search", who: "the AI", broken: "The policy search isn't working" },
  google: { title: "Google", who: "Google", broken: "Google isn't working" },
  jobs: { title: "Jobs", who: "Mizan", broken: "Background jobs aren't working" },
};

export const WHERE: Record<Schemas["Where"], string> = {
  extraction: "Reading documents",
  ask: "Ask Mizan",
  investigation: "Explaining",
  email_draft: "Writing emails",
  question: "Searching policies",
  document: "Preparing policies",
  google_sheet: "Google Sheet",
  google_email: "Sending emails",
  google_connection: "Connection to Google",
  api: "Mizan's pages",
  background: "Background work",
};

const first = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

export const WENT_WRONG: Record<Schemas["Kind"], (who: string) => string> = {
  timeout: (who) => `${first(who)} didn't answer in time`,
  connection: (who) => `Mizan couldn't reach ${who}`,
  rate_limited: (who) => `Too many calls to ${who} at once`,
  server_error: (who) => `${first(who)} had a problem of its own`,
  not_authorised: (who) => `${first(who)} refused Mizan's key or permission`,
  bad_request: (who) => `${first(who)} refused the request`,
  bad_answer: (who) => `The answer from ${who} couldn't be used`,
  daily_limit: (who) => `The calls that ${who} allows for one day are used up`,
  expired: () => "The permission from Google has ended",
  no_access: () => "Google doesn't let Mizan open this",
  api_disabled: () => "This service isn't turned on in Mizan's Google Cloud project",
  bad_client: () => "Google refused Mizan's own client ID or secret",
  no_answer: () => "It started, and never ended",
  job_failed: () => "The last job failed",
  nothing_done: () => "Work is waiting, and nothing is being done",
  unhandled: () => "Something unexpected went wrong in Mizan",
  database: () => "The database refused or didn't answer",
  error: () => "Something went wrong",
};
