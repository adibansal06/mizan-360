/** Confirming and correcting what was read (PRD §3b, G2, G7 and G8). */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import type { components } from "../api/schema";
import { cell, document_, field, result } from "../fixtures";
import { ADMIN, CLERK, hold, MANAGER, open, refuse, reply, requests, respond } from "../testing";

const png = () => new Response("picture", { headers: { "Content-Type": "image/png" } });
beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:page");
  URL.revokeObjectURL = vi.fn();
});

const AMBIGUOUS = field("document_date", null, {
  raw_text: "05/09/2026", page: 1, evidence: "05/09/2026", confidence: "low",
  problem: "ambiguous_date", needs_check: true,
});
const TOTAL = field("grand_total", "1180.00", {
  confidence: "plausible", problem: "evidence_not_found", needs_check: true,
});
const NO_ORDER = field("po_reference", null, { needs_check: true });
const correction = (
  changes: Partial<components["schemas"]["CorrectionOut"]> = {},
): components["schemas"]["CorrectionOut"] => ({
  action: "correct", read_value: "1180.00", found_on_page: true, reason: "The 8 is a 3",
  by: "Asha Clerk", at: "2026-12-27T05:00:00Z", ...changes,
});
const row = (cells: Record<string, components["schemas"]["ValueOut"]>) => ({
  kind: "line" as const, position: 1, page: 1, evidence: "BR-6205 120", cells,
});
const doc = (changes: Parameters<typeof document_>[0] = {}) =>
  document_({ status: "needs_review", fields: [AMBIGUOUS, TOTAL, NO_ORDER], ...changes });

function show(document: unknown, me = CLERK) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, document);
  respond("GET image", png());
  open("/documents/inv-1");
}
const button = (name: string | RegExp) => screen.queryByRole("button", { name });
const click = async (name: string | RegExp) =>
  userEvent.click(await screen.findByRole("button", { name }));
const sent = async (n = 0) => (await requests("PATCH fields")[n]!.json()) as unknown;

test("one click confirms a value as it is, against the version on the screen", async () => {
  show(doc());
  await screen.findByText(/3 values still need checking/);
  const send = hold("PATCH fields");
  const confirm = await screen.findByRole("button", { name: "Confirm Grand total" });
  act(() => {
    for (let n = 0; n < 3; n++) confirm.click();
  });
  const settled = field("grand_total", "1180.00", {
    confidence: "human_confirmed",
    correction: correction({ action: "confirm", reason: null }),
  });
  const after = doc({ version: 5, fields: [AMBIGUOUS, settled, NO_ORDER] });
  reply("GET inv-1", 200, after);
  await send(200, after);
  await screen.findByText(/2 values still need checking/);
  expect(requests("PATCH fields")).toHaveLength(1);
  expect(await sent()).toEqual({
    version: 4,
    changes: [{ name: "grand_total", line: null, action: "confirm", value: null, reason: null }],
  });
  expect(screen.getByText("Confirmed by a person")).toBeTruthy();
  expect(button("Confirm Grand total")).toBeNull();
  expect(button("Confirm Date")).toBeNull(); // no certain value, so there is nothing to confirm
});

test("a correction needs a reason, and shows what was read, who, when and why", async () => {
  show(doc());
  await click("Correct Grand total");
  const input = screen.getByLabelText<HTMLInputElement>("Grand total");
  expect(document.activeElement).toBe(input);
  await userEvent.clear(input);
  await userEvent.type(input, "1130.00");
  await click("Save");
  await screen.findByText("Write a reason first");
  expect(requests("PATCH fields")).toHaveLength(0);
  await userEvent.type(screen.getByLabelText(/Reason/), " The 8 is a 3 ");
  const corrected = field("grand_total", "1130.00", {
    confidence: "human_confirmed", correction: correction({ found_on_page: false }),
  });
  const after = doc({ version: 5, fields: [AMBIGUOUS, corrected, NO_ORDER] });
  reply("PATCH fields", 200, after);
  reply("GET inv-1", 200, after);
  await click("Save");
  const total = within(
    (await screen.findByText("Corrected")).closest<HTMLElement>("[data-field]")!,
  );
  expect(total.getByText("1,130.00")).toBeTruthy();
  expect(total.getByText(/Read before: 1,180.00/)).toBeTruthy();
  expect(total.getByText(/Asha Clerk, 27 Dec 2026/)).toBeTruthy();
  expect(total.getByText(/The 8 is a 3/)).toBeTruthy();
  expect(total.getByText(/not found in the page/)).toBeTruthy();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(await sent()).toEqual({
    version: 4,
    changes: [
      { name: "grand_total", line: null, action: "correct", value: "1130.00", reason: "The 8 is a 3" },
    ],
  });
});

test("G2: when it changed meanwhile, the text stays and can be saved after a look", async () => {
  show(doc());
  await click("Correct Grand total");
  const input = screen.getByLabelText<HTMLInputElement>("Grand total");
  await userEvent.clear(input);
  await userEvent.type(input, "1130.00");
  await userEvent.type(screen.getByLabelText(/Reason/), "Misread");
  refuse("PATCH fields", 409, "document_changed", "This changed while you were editing.");
  // Someone else has just given another value, so this one isn't marked any more.
  const theirs = field("grand_total", "1150.00", {
    confidence: "human_confirmed", correction: correction({ by: "Ravi Manager" }),
  });
  reply("GET inv-1", 200, doc({ version: 7, fields: [AMBIGUOUS, theirs, NO_ORDER] }));
  await click("Save");
  await screen.findByText(/This changed while you were editing/);
  await screen.findByText("1,150.00");
  expect(screen.getByLabelText<HTMLInputElement>("Grand total").value).toBe("1130.00");
  expect(screen.getByLabelText<HTMLInputElement>(/Reason/).value).toBe("Misread");
  expect(requests("PATCH fields")).toHaveLength(1); // never sent again by itself
  reply("PATCH fields", 200, doc({ version: 8 }));
  reply("GET inv-1", 200, doc({ version: 8 }));
  await click("Save");
  await waitFor(() => expect(requests("PATCH fields")).toHaveLength(2));
  expect(await sent(1)).toMatchObject({ version: 7 });
});

test("a change behind an open editor isn't overwritten: the first version is sent", async () => {
  show(doc({ check_status: "waiting" })); // so the page asks again by itself
  await click("Correct Grand total");
  await userEvent.type(screen.getByLabelText(/Reason/), "Misread");
  reply("GET inv-1", 200, doc({ version: 9, document_number: "NEWER-1" }));
  await screen.findByRole("heading", { name: "NEWER-1" });
  expect(screen.getByLabelText<HTMLInputElement>(/Reason/).value).toBe("Misread");
  await userEvent.type(screen.getByLabelText("Grand total"), "1");
  refuse("PATCH fields", 409, "document_changed", "This changed while you were editing.");
  reply("GET inv-1", 200, doc({ version: 9 }));
  await click("Save");
  await screen.findByText(/This changed while you were editing/);
  expect(await sent()).toMatchObject({ version: 4 });
}, 10_000);

test("a refused value says why beside it, in plain words", async () => {
  show(doc());
  await click("Correct Grand total");
  await userEvent.type(screen.getByLabelText(/Reason/), "Misread");
  reply("PATCH fields", 422, {
    error: {
      code: "invalid_fields", message: "Some values can't be saved, so nothing was", request_id: "r",
      details: [{ field: "grand_total", problem: "same_value" }],
    },
  });
  await click("Save");
  await screen.findByText(/already the value/);
  expect(screen.getByLabelText<HTMLInputElement>(/Reason/).value).toBe("Misread");
  expect(document.body.textContent).not.toContain("same_value");
});

test("a date is chosen without guessing which part is the month", async () => {
  show(doc());
  await click("Correct Date");
  expect(screen.getByLabelText<HTMLInputElement>("Date").type).toBe("date");
});

test("a missing order number can be said not to be printed, the date can't", async () => {
  show(doc());
  reply("PATCH fields", 200, doc({ version: 5 }));
  reply("GET inv-1", 200, doc({ version: 5 }));
  expect(await screen.findByRole("button", { name: "Not printed: Order number" })).toBeTruthy();
  expect(button("Not printed: Date")).toBeNull();
  expect(button("Not printed: Grand total")).toBeNull();
  await click("Not printed: Order number");
  await waitFor(() => expect(requests("PATCH fields")).toHaveLength(1));
  expect(await sent()).toMatchObject({ changes: [{ name: "po_reference", action: "not_printed" }] });
});

test("a value that was read but isn't printed needs a reason", async () => {
  show(doc({ fields: [field("po_reference", "PO-1")] }));
  await click("Correct Order number");
  await userEvent.click(screen.getByLabelText("It isn't printed on this document"));
  await userEvent.type(screen.getByLabelText(/Reason/), "That is the challan");
  reply("PATCH fields", 200, doc());
  reply("GET inv-1", 200, doc());
  await click("Save");
  await waitFor(() => expect(requests("PATCH fields")).toHaveLength(1));
  expect(await sent()).toMatchObject({
    changes: [{ action: "not_printed", value: null, reason: "That is the challan" }],
  });
});

test("one cell of a row is corrected, and the row is named", async () => {
  const qty = cell("120", { confidence: "plausible", problem: "wrong_column", needs_check: true });
  show(doc({ fields: [field("document_number", "UB-1")], lines: [row({ qty, unit: cell("NOS") })] }));
  await click("Correct Quantity, row 1");
  const input = screen.getByLabelText("Quantity, row 1");
  await userEvent.clear(input);
  await userEvent.type(input, "100");
  await userEvent.type(screen.getByLabelText(/Reason/), "Misread");
  reply("PATCH fields", 200, doc());
  reply("GET inv-1", 200, doc());
  await click("Save");
  await waitFor(() => expect(requests("PATCH fields")).toHaveLength(1));
  expect(await sent()).toMatchObject({
    changes: [{ name: "qty", line: { kind: "line", position: 1 }, value: "100" }],
  });
});

test("a value that needs no check can be corrected too, also in a row", async () => {
  show(doc({ fields: [field("document_number", "UB-1"), field("due_date", null)], lines: [row({ qty: cell("120"), unit: cell("NOS") })] }));
  expect(await screen.findByRole("button", { name: "Correct Number" })).toBeTruthy();
  expect(button("Confirm Number")).toBeNull();
  expect(button("Correct Unit, row 1")).toBeNull();
  await click("Correct a value in row 1");
  expect(button("Correct Unit, row 1")).toBeTruthy();
  await click("Add a value that was missed");
  expect(button("Correct Due date")).toBeTruthy();
});

test("only a Finance Manager can say that an order's line is a service", async () => {
  const supply = cell("service", { confidence: "plausible", problem: "evidence_not_found" });
  const order = doc({ doc_type: "purchase_order", fields: [field("document_number", "PO-1")], lines: [row({ goods_or_service: supply })] });
  show(order);
  await click("Correct a value in row 1");
  expect(button("Confirm Goods or service, row 1")).toBeNull();
  await click("Correct Goods or service, row 1");
  const options = within(screen.getByLabelText("Goods or service, row 1")).getAllByRole("option");
  expect(options.map((option) => option.textContent)).toEqual(["Choose…", "Goods"]);
  expect(screen.getByText(/Only a Finance Manager can say that this is a service/)).toBeTruthy();
});

test("a Finance Manager can, also by confirming it", async () => {
  const supply = cell("service", { confidence: "plausible", problem: "evidence_not_found" });
  show(doc({ doc_type: "purchase_order", fields: [field("document_number", "PO-1")], lines: [row({ goods_or_service: supply })] }), MANAGER);
  await click("Correct a value in row 1");
  expect(button("Confirm Goods or service, row 1")).toBeTruthy();
});

test("an admin sees the values and the corrections, and no button", async () => {
  const corrected = field("grand_total", "1130.00", { confidence: "human_confirmed", correction: correction() });
  show(doc({ fields: [AMBIGUOUS, corrected] }), ADMIN);
  await screen.findByText("Corrected");
  expect(button(/^(Confirm|Correct|Not printed|Add a value)/)).toBeNull();
});

test("nothing can be corrected while the type is in question", async () => {
  show(doc({ type_mismatch: true, detected_type: "purchase_order" }));
  await screen.findByText(/Which is it/);
  expect(button(/^(Confirm|Correct) /)).toBeNull();
});

test("the keyboard goes from one value that needs a check to the next", async () => {
  show(doc());
  const focused = () => document.activeElement?.getAttribute("data-field");
  await click("Go to the next one");
  expect(focused()).toBe("document_date");
  await click("Go to the next one");
  expect(focused()).toBe("grand_total");
  await click("Go to the next one");
  await click("Go to the next one");
  expect(focused()).toBe("document_date"); // and around
});

test("G8: a page that can't be read is said in plain words", async () => {
  show(doc({ unreadable_pages: [2], fields: [field("document_number", "UB-1")] }));
  await screen.findByText(/Page 2 can't be read. It may be blurred or damaged. Upload a clearer copy/);
  expect(screen.getByText(/stays in review/)).toBeTruthy();
});

const person = (
  changes: Partial<components["schemas"]["ByPersonOut"]> = {},
): components["schemas"]["ByPersonOut"] => ({
  document_id: "inv-1", document_type: "invoice", document_number: "UB-7724", kind: "line", line: 1,
  name: "qty", marks: ["changed"], raw_text: "120", read_value: "120", value: "60",
  by: "Demo AP Executive", reason: "Told by phone", ...changes,
});
async function listed(...by_people: components["schemas"]["ByPersonOut"][]) {
  reply("GET me", 200, MANAGER);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result({ by_people }));
  open("/documents/inv-1/result");
  const title = await screen.findByRole("heading", { name: "Look at these before you decide" });
  return within(title.closest("section")!).getAllByRole("listitem");
}

test("the result says what was read, what counts now, who changed it and why", async () => {
  const [item] = await listed(person());
  expect(item!.textContent).toContain(
    "Invoice UB-7724, row 1, quantity: read as 120, changed to 60 by Demo AP Executive. Reason: Told by phone",
  );
  expect(item!.querySelector("a")!.getAttribute("href")).toBe("/documents/inv-1");
  expect((button("Review and confirm") as HTMLButtonElement).disabled).toBe(false); // it blocks nothing
});

test("every kind of change has its own words, and one entry with its marks", async () => {
  const header = { kind: null, line: null, reason: null };
  const items = await listed(
    person({ ...header, name: "vendor_gstin", raw_text: "06ZQ", read_value: "06ZQ", value: null }),
    person({ ...header, name: "document_date", raw_text: "05/09/2026", read_value: null, value: "2026-09-05" }),
    person({ ...header, name: "po_reference", raw_text: null, read_value: null, value: "PO-1" }),
    person({ ...header, name: "po_reference", document_id: "inv-2", raw_text: null, read_value: null, value: null, marks: ["not_printed"] }),
    person({ ...header, name: "grand_total", raw_text: "₹56,999.00", read_value: "56999.00", value: "56999.00", marks: ["not_on_page"] }),
    person({
      document_id: "po-1", document_type: "purchase_order", document_number: "PO-1", name: "goods_or_service",
      raw_text: "goods", read_value: "goods", value: "service", marks: ["changed", "not_on_page", "made_a_service"],
    }),
  );
  const words = items.map((item) => item.textContent);
  expect(words).toHaveLength(6);
  expect(words[0]).toContain("Invoice UB-7724, supplier GSTIN: read as 06ZQ, marked as not printed by Demo AP Executive.");
  expect(words[0]).not.toContain("Reason");
  expect(words[1]).toContain("date: read as 05/09/2026 (not certain), changed to 5 Sep 2026 by");
  expect(words[2]).toContain("order number: nothing was read, given as PO-1 by");
  expect(words[4]).toContain("grand total: read as ₹56,999.00, confirmed by");
  expect(words[3]).toContain("order number: nothing was read, marked as not printed by Demo AP Executive.");
  expect(words[3]).toContain("Not printed, says a person");
  expect(words[4]).toContain("Not found on the page");
  expect(words[5]).toContain("Purchase order PO-1, row 1, goods or service: read as goods, changed to service by");
  expect(words[5]).toContain("Not found on the page");
  expect(words[5]).toContain("Service, so no goods receipt is needed");
});

test("while a check waits or has failed, the invoice can't be decided", async () => {
  reply("GET me", 200, MANAGER);
  reply("GET inv-1", 200, document_({ check_status: "failed" }));
  reply("GET result", 200, result());
  open("/documents/inv-1/result");
  await screen.findByText(/last check failed, so try it again before you decide/);
  expect((button("Review and confirm") as HTMLButtonElement).disabled).toBe(true);
  expect(button("Try again")).toBeTruthy();
});
