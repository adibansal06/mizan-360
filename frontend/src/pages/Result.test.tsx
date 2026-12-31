/** The result of an invoice, and a Finance Manager's hold or reject. */
import { act, cleanup, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import {
  decision, document_, email, emails, field, linked, listed, options, reason, refusal, result, run,
  sync, unread, vendor,
} from "../fixtures";
import { ADMIN, browser, CLERK, hold, MANAGER, open, refuse, reply, requests } from "../testing";

function show(answer: unknown, me = MANAGER, doc: unknown = document_()) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, doc);
  reply("GET result", 200, answer);
  open("/documents/inv-1/result");
}
const text = () => document.body.textContent;
const choice = (name: string) => screen.queryByRole<HTMLInputElement>("radio", { name });
const choose = async (name: string) =>
  userEvent.click(await screen.findByRole("radio", { name }));
const review = () => userEvent.click(button("Review and confirm")!);
const button = (name: string) => screen.queryByRole("button", { name });

test("the outcome, every reason, the quantities and the policy version are shown", async () => {
  const reasons = [
    reason("Line 1: 120 invoiced, but only 100 accepted.", { difference: "20" }),
    reason("The vendor hasn't been confirmed by a person yet.", {
      outcome: "NEEDS_REVIEW", rule: null, code: "vendor_unconfirmed", line: null,
    }),
  ];
  show(result({ run: run({ reasons }) }));
  await screen.findByText("Line 1: 120 invoiced, but only 100 accepted.");
  expect(screen.getByText("The vendor hasn't been confirmed by a person yet.")).toBeTruthy();
  expect(screen.getByText("Ball bearing: billed 120, accepted 100")).toBeTruthy();
  const boxes = [...document.querySelectorAll("dl[aria-label=Quantities] > div")];
  expect(boxes.map((box) => box.textContent)).toEqual([
    "Ordered120NIS-PO-2318", "Accepted100GRN-5", "Billed12020 too many",
  ]);
  expect(text()).toContain("₹8,500.00 each");
  expect(text()).toContain("Policy version 3");
  expect(text()).toContain("Not checked yet: totals, the same invoice sent twice");
  expect(text()).not.toMatch(/MISMATCH|QTY_VS|TOTALS|DUPLICATE|vendor_unconfirmed/);
});

test("a case that closed by itself says why, and nothing reads as approved", async () => {
  const closed = { ...result().case!, status: "closed" as const, closed_because: ["vendor_unconfirmed"] };
  show(result({ run: run({ outcome: "MATCHED", reasons: [] }), case: closed, options: options("cleared", "hold", "reject") }));
  await screen.findByText(/closed by itself.*the vendor wasn't confirmed.*Nobody has cleared it/);
  expect(text()).not.toMatch(/approved/i);
  expect(choice("Approve as invoiced")).toBeNull();
});

test("a duplicate links to the other invoice", async () => {
  const other_invoice = {
    document_id: "inv-0", number: "UB-7790", date: "2026-10-14", amount: "12649.60",
  };
  const copy = reason("Invoice UB-7790 has the same number.", {
    outcome: "HOLD", rule: "DUPLICATE_HARD", code: "duplicate", line: null, other_invoice,
  });
  show(result({ run: run({ outcome: "HOLD", reasons: [copy] }) }));
  const link = await screen.findByRole("link", { name: "See invoice UB-7790" });
  expect(link.getAttribute("href")).toBe("/documents/inv-0");
});

test("a large price is shown exactly", async () => {
  const [line] = run().lines;
  show(result({ run: run({ lines: [{ ...line!, invoice_price: "9007199254740993.0100" }] }) }));
  await screen.findByText(/billed at ₹9,00,71,99,25,47,40,993\.01/);
});

test.each([
  ["MATCHED", "Matched, ready to clear"],
  ["MATCHED_WITHIN_TOLERANCE", "Matched within the limits, ready to clear"],
] as const)("%s never reads as approved", async (outcome, words) => {
  show(result({ run: run({ outcome, reasons: [] }), case: null, options: options("cleared", "hold", "reject") }));
  await screen.findByText(words);
  expect(text()).not.toMatch(/approved/i);
  expect(choice("Approve as invoiced")).toBeNull();
});

test("G9: a missing goods receipt is said in plain words", async () => {
  const waiting = reason("Line 1: waiting for a goods receipt on order PO-1.", {
    outcome: "INCOMPLETE", rule: null, code: "awaiting_receipt",
  });
  const [line] = run().lines;
  const lines = [{ ...line!, outcome: "INCOMPLETE" as const, accepted: null, receipts: [] }];
  show(result({ run: run({ outcome: "INCOMPLETE", reasons: [waiting], lines }) }));
  await screen.findByText("Waiting for goods receipt");
  expect(screen.getByText(/checked again when the receipt arrives/)).toBeTruthy();
  expect(screen.getByText("No receipt yet")).toBeTruthy();
});

/** Everything refused, with these words for each decision. */
const refused = (cleared: ReturnType<typeof refusal>, rest = refusal("forbidden", "Only a Finance Manager can")) =>
  options().map((each) => ({ ...each, refusal: each.decision === "cleared" ? cleared : rest }));

test("the page shows the server's own reason, and no button", async () => {
  const why = "Only an invoice that matches can be cleared. A Finance Manager can approve, hold or reject this one";
  show(result({ options: refused(refusal("not_matched", why)) }), CLERK);
  await screen.findByText(`${why}.`);
  expect(screen.queryByRole("radio")).toBeNull();
  expect(button("Review and confirm")).toBeNull();
  expect(screen.queryByRole("textbox")).toBeNull();
});

test("who changed a value stands above the refusal to clear it", async () => {
  const why = "You corrected or confirmed an important value on this invoice, so someone else must decide. Another AP Executive or a Finance Manager can";
  const changed = {
    document_id: "inv-1", document_type: "invoice" as const, document_number: "UB-7724", kind: null,
    line: null, name: "grand_total", marks: ["changed" as const], raw_text: "118", read_value: "118",
    value: "11800.00", by: "Asha Clerk", reason: "Checked the paper copy",
  };
  show(result({
    run: run({ outcome: "MATCHED", reasons: [] }), by_people: [changed],
    options: refused(refusal("corrected_by_you", why)),
  }), CLERK);
  const refusalText = await screen.findByText(`${why}.`);
  const value = screen.getByText(/read as ₹118.00, changed to ₹11,800.00 by Asha Clerk/);
  expect(value.compareDocumentPosition(refusalText)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(choice("Clear")).toBeNull();
});

test("an admin sees that the role can't decide", async () => {
  const why = "Your role can't decide about invoices. An AP Executive or a Finance Manager can";
  show(result({ options: refused(refusal("forbidden", why), refusal("forbidden", why)) }), ADMIN);
  await screen.findByText(`${why}.`);
});

test("a clerk clears a matched invoice without a reason, and it no longer says ready to clear", async () => {
  const matched = { run: run({ outcome: "MATCHED" as const, reasons: [] }) };
  const doc = document_({ fields: [field("grand_total", "11121.50")], vendor_name: "Kalpanik Fasteners" });
  show(result({ ...matched, options: options("cleared") }), CLERK, doc);
  await screen.findByText("Matched, ready to clear");
  expect(choice("Hold")).toBeNull();
  expect(choice("Clear")!.checked).toBe(false); // nothing is chosen for the person
  await review();
  await screen.findByText("Choose what should happen first");
  reply("POST decisions", 201, decision({ decision: "cleared" }));
  reply("GET inv-1", 200, document_());
  const cleared = decision({
    decision: "cleared", reason: null, approved_amount: "11800.00", invoice_total: "11800.00",
  });
  reply("GET result", 200, result({ ...matched, options: [], decisions: [cleared] }));
  await choose("Clear");
  await review();
  await screen.findByText("Clear ₹11,121.50 for Kalpanik Fasteners? This is final.");
  await userEvent.click(button("Cancel")!);
  expect(screen.queryByText(/This is final\.$/, { selector: "[role=alert]" })).toBeNull();
  await review();
  expect(requests("POST decisions")).toHaveLength(0);
  await userEvent.click(button("Yes, clear it")!);
  await waitFor(() => expect(screen.getAllByText("Cleared").length).toBeGreaterThan(0));
  expect(await requests("POST decisions")[0]!.json()).toEqual({
    run_id: "run-1", decision: "cleared", reason: null,
  });
  expect(screen.getByText("₹11,800.00")).toBeTruthy();
  expect(text()).not.toContain("ready to clear");
  expect(choice("Clear")).toBeNull();
});

test("the proposed difference is never filled in as the amount", async () => {
  const doc = document_({ fields: [field("grand_total", "13900.00"), field("currency", "INR")] });
  show(result({ proposed_difference: "4900.00" }), MANAGER, doc);
  await choose("Approve another amount");
  expect(text()).toContain("Proposed, not a payable amount: ₹4,900.00");
  const amount = screen.getByLabelText<HTMLInputElement>(/Amount to pay/);
  expect(amount.value).toBe("");

  await userEvent.type(amount, "9,00");
  await userEvent.click(button("Review and confirm")!);
  await screen.findByText(/Write the amount in figures/);
  await userEvent.clear(amount);
  await userEvent.type(amount, "9000.50");
  await userEvent.click(button("Review and confirm")!);
  await screen.findByText(/Choose why/);
  await userEvent.selectOptions(screen.getByLabelText("Why another amount"), "awaiting_credit_note");
  await userEvent.type(screen.getByLabelText("What the amount is based on"), "CN-332 follows");
  expect(requests("POST decisions")).toHaveLength(0);
  refuse("POST decisions", 422, "invalid_decision", "Nothing was saved. Look at the fields");
  await userEvent.click(button("Review and confirm")!);
  await screen.findByText(/Approve ₹9,000.50 for .*\? The invoice asks for ₹13,900.00\. This is final\./);
  expect(requests("POST decisions")).toHaveLength(0);
  await userEvent.click(button("Yes, approve it")!);
  await waitFor(() => expect(requests("POST decisions")).toHaveLength(1));
  expect(await requests("POST decisions")[0]!.json()).toEqual({
    run_id: "run-1", decision: "approve_with_adjustment", reason: null,
    approved_amount: "9000.50", reason_code: "awaiting_credit_note", basis: "CN-332 follows",
  });
});

test("an amount may be typed as the app shows it, is sent without commas and confirmed in full", async () => {
  const doc = document_({ fields: [field("grand_total", "123456.50"), field("currency", "INR")] });
  show(result(), MANAGER, doc);
  await choose("Approve another amount");
  await userEvent.type(screen.getByLabelText(/Amount to pay/), "51,035.00");
  await userEvent.selectOptions(screen.getByLabelText("Why another amount"), "other");
  await userEvent.type(screen.getByLabelText("What the amount is based on"), "CN-332");
  await review();
  await screen.findByText(/^Approve ₹51,035\.00 for .* asks for ₹1,23,456\.50\. This is final\.$/);
  reply("POST decisions", 201, decision());
  await userEvent.click(button("Yes, approve it")!);
  await waitFor(() => expect(requests("POST decisions")).toHaveLength(1));
  expect(await requests("POST decisions")[0]!.json()).toMatchObject({ approved_amount: "51035.00" });
});

test("the top shows the first sentence as the title, the rest below it, and GSTIN in capitals", async () => {
  const gate = reason(
    "Vendor gstin on invoice X02/001 must be checked by a person. Until then Mizan can't check: the supplier's GSTIN.",
    { outcome: "NEEDS_REVIEW", rule: "TRUST_GATE", line: null },
  );
  show(result({ run: run({ reasons: [gate], lines: [] }) }));
  const top = within(await screen.findByRole("region", { name: "Where this invoice stands" }));
  const title = top.getByText("Vendor GSTIN on invoice X02/001 must be checked by a person.");
  const rest = top.getByText("Until then Mizan can't check: the supplier's GSTIN.");
  expect(title.className).toContain("font-semibold");
  expect(rest.className).not.toMatch(/font-(semi)?bold|text-lead/);
  expect(text()).not.toContain("gstin");
});

test("an adjustment shows both amounts, the reason and the basis", async () => {
  const adjusted = decision({
    decision: "approve_with_adjustment", reason: null, approved_amount: "9000.50",
    invoice_total: "13900.00", reason_code: "qty_short_received", basis: "CN-332 follows",
  });
  show(result({ options: [], decisions: [adjusted] }));
  expect(await screen.findAllByText("Approved with an adjustment")).toHaveLength(2);
  for (const words of ["₹9,000.50", "₹13,900.00", "Less was received than invoiced", "CN-332 follows", "Ravi Manager"]) {
    expect(text()).toContain(words);
  }
});

test("a Finance Manager holds an invoice, with a reason", async () => {
  show(result());
  await choose("Hold");
  await review();
  await screen.findByText("Write a reason first");
  expect(requests("POST decisions")).toHaveLength(0);

  await userEvent.type(screen.getByLabelText(/Reason/), "  Asked the vendor ");
  reply("POST decisions", 201, decision());
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result({
    decisions: [decision()], options: options("approve_as_invoiced", "reject"),
  }));
  await review();
  await screen.findByText(/^Hold this invoice of .* Another decision can follow\.$/);
  await userEvent.click(button("Yes, hold it")!);
  await screen.findByText("Asked the vendor");
  expect(screen.getByText("Asked the vendor")).toBeTruthy();
  expect(await requests("POST decisions")[0]!.json()).toEqual({
    run_id: "run-1", decision: "hold", reason: "Asked the vendor",
  });
  expect(choice("Hold")).toBeNull(); // this same result is already on hold
  expect(choice("Reject")).toBeTruthy();
});

test("clicks faster than the page can switch the button off send one decision", async () => {
  show(result());
  await choose("Hold");
  await userEvent.type(screen.getByLabelText(/Reason/), "Too many");
  await review();
  const send = hold("POST decisions");
  const yes = button("Yes, hold it")!;
  act(() => {
    for (let n = 0; n < 3; n++) yes.click();
  });
  await send(201, decision());
  expect(requests("POST decisions")).toHaveLength(1);
});

test("a rejected invoice can't be decided again", async () => {
  const rejected = decision({ decision: "reject" });
  show(result({ case: { ...result().case!, status: "decided" }, decisions: [rejected], options: [] }));
  await waitFor(() => expect(screen.getAllByText("Rejected").length).toBeGreaterThan(0));
  expect(choice("Reject")).toBeNull();
});

test("409: a newer result is shown, and the decision isn't sent again by itself", async () => {
  show(result());
  await choose("Reject");
  await userEvent.type(screen.getByLabelText(/Reason/), "Too many");
  refuse("POST decisions", 409, "newer_result", "This invoice was checked again. Look at the result");
  reply("GET inv-1", 200, document_());
  const sendNewer = hold("GET result");
  await review();
  await screen.findByText(/^Reject this invoice of .* This is final\.$/);
  await userEvent.click(button("Yes, reject it")!);

  await screen.findByText(/was checked again.*Nothing was saved/);
  expect((button("Review and confirm") as HTMLButtonElement).disabled).toBe(true); // until the new one is here
  await sendNewer(200, result({ run: run({ id: "run-2", reasons: [reason("Line 1: a new reason.")] }) }));
  await screen.findByText("Line 1: a new reason.");
  expect(requests("POST decisions")).toHaveLength(1);
  expect(screen.getByLabelText<HTMLTextAreaElement>(/Reason/).value).toBe("Too many");

  reply("POST decisions", 201, decision({ decision: "reject", run_id: "run-2" }));
  await review();
  await userEvent.click(button("Yes, reject it")!);
  await waitFor(() => expect(requests("POST decisions")).toHaveLength(2));
  expect(await requests("POST decisions")[1]!.json()).toMatchObject({ run_id: "run-2" });
});

test("while the check is waiting the page asks, then shows the result and stops", async () => {
  show(result({ run: null, case: null }), CLERK, document_({ check_status: "waiting" }));
  await screen.findByText(/Being compared/);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result());
  await screen.findByText("Line 1: 120 invoiced, but only 100 accepted.");
  await new Promise((resolve) => setTimeout(resolve, 2500));
  expect(requests("GET inv-1")).toHaveLength(2);
  expect(requests("GET result")).toHaveLength(2);
}, 10_000);

test("an invoice that couldn't be read has no result, and says why", async () => {
  const failed = unread({ status: "failed", failure_reason: "ai_unavailable" });
  show(result({ run: null, case: null }), CLERK, failed);
  await screen.findByText(/Couldn't read this automatically/);
  expect(button("Retry")).toBeTruthy();
  await screen.findByText(/no result yet/);
});

test("a failed check is explained, and the last result stays", async () => {
  show(result(), CLERK, document_({ check_status: "failed" }));
  await screen.findByText(/Couldn't compare/);
  await screen.findByText("Line 1: 120 invoiced, but only 100 accepted.");
  expect(button("Try again")).toBeTruthy();
});

test("a question about an older result goes away when a newer one arrives", async () => {
  show(result());
  await choose("Reject");
  await userEvent.type(screen.getByLabelText(/Reason/), "Too many");
  await review();
  await screen.findByRole("button", { name: "Yes, reject it" });

  const newer = run({ id: "run-2", reasons: [reason("Line 1: a new reason.")] });
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result({ run: newer }));
  act(() => void window.dispatchEvent(new Event("visibilitychange"))); // back to this tab
  await screen.findByText("Line 1: a new reason.");
  expect(button("Yes, reject it")).toBeNull();
  expect(choice("Reject")!.checked).toBe(true);
  expect(requests("POST decisions")).toHaveLength(0);
});

// ---- The tracker ----

const decided = (changes: Parameters<typeof sync>[0]) =>
  result({ decisions: [decision({ decision: "reject" })], options: [], sync: sync(changes) });

test("a decision that waits for Google says so, with the reason, and the page looks again", async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  show(decided({ reason: "google_unavailable" }));
  await screen.findByText("Decision saved. Sync pending");
  expect(text()).toContain("Google didn't answer.");
  expect(button("Retry")).toBeNull();
  reply("GET result", 200, decided({ status: "written", written_at: "2026-12-29T05:00:00Z" }));
  await act(() => vi.advanceTimersByTimeAsync(5000));
  await screen.findByText("Written to the tracker");
  vi.useRealTimers();
});

test.each(["failed", "paused", "needs_reconnect"] as const)("%s can be tried again", async (status) => {
  show(decided({ status, reason: "tracker_unreachable" }), CLERK);
  reply("POST retry", 202, sync());
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, decided({}));
  await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await screen.findByText("Decision saved. Sync pending");
  expect(requests("POST retry")).toHaveLength(1);
});

test("a conflict shows both values, and a person chooses", async () => {
  const conflicts = [{ column: "Status", in_tracker: "Paid by cheque", from_mizan: "Rejected" }];
  show(decided({ status: "conflict", reason: "changed_in_tracker", attempt: 2, conflicts }));
  const row = within((await screen.findByText("Paid by cheque")).closest("tr")!);
  expect(row.getByText("Rejected")).toBeTruthy();
  reply("POST resolve", 202, sync());
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, decided({}));
  await userEvent.click(button("Keep the tracker's value")!);
  await screen.findByText("Decision saved. Sync pending");
  expect(await requests("POST resolve")[0]!.json()).toEqual({ choice: "keep_tracker", attempt: 2 });
});

test("a deleted row is added again only if a person wants it", async () => {
  show(decided({ status: "row_missing", reason: "row_missing" }));
  await screen.findByText(/Its row was deleted/);
  expect(button("Leave it out")).toBeTruthy();
  expect(button("Add it again")).toBeTruthy();
});

test("an admin sees it, but can't choose", async () => {
  show(decided({ status: "failed", reason: "key_twice" }), ADMIN);
  await screen.findByText(/same hidden key/);
  expect(button("Retry")).toBeNull();
});

test("a case that never was open says nothing about closing", async () => {
  const closed = { ...result().case!, status: "closed" as const, closed_because: [] };
  show(result({ run: run({ outcome: "MATCHED", reasons: [] }), case: closed }));
  await screen.findByText("Matched, ready to clear");
  expect(text()).not.toContain("closed by itself");
});

// ---- The top ----

const steps = async () =>
  within(await screen.findByRole("region", { name: "Where this invoice stands" }))
    .getAllByRole("listitem")
    .map((item) => item.textContent);

test("the top says in one line what is wrong, who acts next, and how far it is", async () => {
  const doc = document_({ fields: [field("grand_total", "56817.00"), field("currency", "INR")] });
  show(result(), MANAGER, doc);
  await waitFor(async () =>
    expect(await steps()).toEqual([
      expect.stringMatching(/^ReadUploaded 27 Dec/),
      "Compared1 problem",
      "SupplierNot asked yet",
      "DecisionNeeded now",
      "Google SheetAfter the decision",
    ]),
  );
  expect(screen.getByText("₹56,817.00")).toBeTruthy();
  expect(screen.getByText(/Needs a Finance Manager's decision\./)).toBeTruthy();
});

test("the steps say it when something failed, or nobody knows", async () => {
  reply("GET emails", 200, emails({ emails: [email({ state: "unknown", error: "no_answer" })] }));
  show(decided({ status: "needs_reconnect" }), MANAGER, document_({ check_status: "failed" }));
  await waitFor(async () =>
    expect((await steps()).slice(1)).toEqual([
      "ComparedThe last check failed",
      "SupplierNot sure it was sent",
      "DecisionRejected",
      "Google SheetNot written: Google must be connected again",
    ]),
  );
});

test("a price that differs shows both prices", async () => {
  const [line] = run().lines;
  const dear = reason("Line 1: the price differs.", { rule: "PRICE_VARIANCE", difference: "40.00" });
  const lines = [{ ...line!, order_price: "245.00", invoice_price: "285.00", accepted: "120" }];
  show(result({ run: run({ reasons: [dear], lines }) }));
  await screen.findByText("Ball bearing: billed at ₹285.00, ordered at ₹245.00");
  expect(screen.getByText("₹40.00 too much, for each")).toBeTruthy();
  expect(text()).toContain("120 ordered, accepted: 120, 120 billed");
});

test("the lines that agree stand in a small table", async () => {
  const [line] = run().lines;
  const same = { ...line!, line: 2, description: "Oil seal", outcome: "MATCHED" as const, accepted: "120" };
  show(result({ run: run({ lines: [line!, same] }) }));
  const table = within(await screen.findByRole("table"));
  expect(table.getByText("Oil seal")).toBeTruthy();
  expect(table.queryByText("Ball bearing")).toBeNull();
  expect(screen.getByRole("heading", { name: "What agrees" })).toBeTruthy();
});

// ---- After a decision ----

async function reject(first: unknown[], total: number) {
  show(result());
  await choose("Reject");
  await userEvent.type(screen.getByLabelText(/Reason/), "Too many");
  await review();
  reply("POST decisions", 201, decision({ decision: "reject" }));
  reply("GET inv-1", 200, document_());
  const rejected = decision({ decision: "reject", reason: "Too many" });
  reply("GET result", 200, result({
    next_step: { step: "decided", acts: "nobody" }, options: [], decisions: [rejected],
  }));
  reply("GET documents", 200, { items: first, next_cursor: null, total });
  await userEvent.click(button("Yes, reject it")!);
}

test("after a decision, the next invoice with the same step opens on a click, asked again", async () => {
  await reject([listed({ id: "inv-2" })], 7);
  await screen.findByText("7 more invoices need a decision.");
  expect(screen.getByText("Too many")).toBeTruthy(); // what was saved is still here
  expect(browser.url).toBe("/documents/inv-1/result");
  const asked = new URL(requests("GET documents")[0]!.url).searchParams;
  expect(Object.fromEntries(asked)).toMatchObject({ doc_type: "invoice", step: "decide", sort: "oldest" });

  // Meanwhile somebody else has decided inv-2.
  reply("GET documents", 200, { items: [listed({ id: "inv-3" })], next_cursor: null, total: 6 });
  await userEvent.click(button("Next invoice")!);
  await waitFor(() => expect(browser.url).toBe("/documents/inv-3/result"));
});

test("if nothing else is waiting, it says so", async () => {
  await reject([], 0);
  await screen.findByText("Nothing else is waiting.");
  expect(button("Next invoice")).toBeNull();
  const main = within(screen.getByRole("main"));
  expect(main.getByRole("link", { name: "Home" }).getAttribute("href")).toBe("/");
});

test("the history says who did what", async () => {
  reply("GET history", 200, { items: [
    { action: "document_vendor_linked", who: "mizan", name: null, at: "2026-12-27T04:31:00Z" },
    { action: "invoice_hold", who: "person", name: "Ravi Manager", at: "2026-12-27T05:00:00Z" },
  ] });
  show(result());
  await screen.findByText("Mizan linked it to a vendor.");
  expect(screen.getByText("Ravi Manager put the invoice on hold.")).toBeTruthy();
});

// ---- From the email card to the vendor card ----

test("without an address, a Finance Manager gets to the address box", async () => {
  show(result());
  await userEvent.click(await screen.findByRole("button", { name: "Add an address" }));
  expect(document.activeElement).toBe(screen.getByLabelText("Add an address"));
});

test("a vendor to confirm: a Finance Manager gets there, an AP Executive reads who must do it", async () => {
  const waiting = emails({ about: null, proposed_request: null, ask_first: ["confirm_vendor"], before: [] });
  const link = linked({ status: "not_confirmed", vendor: vendor({ status: "unverified" }), to_confirm: {
    vendor_id: "v-1", name: "Udaharan", gstins: ["06ZQDCU0000D1ZN"], pan: null, gstins_on_no_document: [],
  } as never });
  reply("GET emails", 200, waiting);
  reply("GET vendor", 200, link);
  show(result());
  await screen.findByRole("button", { name: "Confirm this vendor" });
  await userEvent.click(button("Go to “Confirm this vendor”")!);
  expect(document.activeElement).toBe(button("Confirm this vendor"));
  cleanup();

  reply("GET emails", 200, waiting);
  show(result(), CLERK);
  await screen.findByText(/A Finance Manager must confirm the vendor on this page/);
  expect(button("Go to “Confirm this vendor”")).toBeNull();
});

test("a vendor that isn't linked: the email card leads to the vendor card, not to a missing button", async () => {
  const waiting = emails({ about: null, proposed_request: null, ask_first: ["confirm_vendor"], before: [] });
  const link = linked({ status: "none", vendor: null, linked_via: null, linked_at: null });
  reply("GET emails", 200, waiting);
  reply("GET vendor", 200, link);
  show(result());
  await userEvent.click(await screen.findByRole("button", { name: "Go to “Vendor”" }));
  expect(document.activeElement).toBe(document.getElementById("vendor"));
  expect(text()).toContain("Which vendor is this? The invoice isn't linked to one yet.");
  expect(text()).not.toMatch(/Confirm this vendor|Nobody has confirmed it/);
  cleanup();

  reply("GET emails", 200, waiting);
  reply("GET vendor", 200, link);
  show(result(), CLERK);
  await screen.findByText(/The vendor must be linked on this page before an email can go out/);
  expect(button("Go to “Vendor”")).toBeNull();
});
