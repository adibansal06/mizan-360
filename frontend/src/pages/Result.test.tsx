/** The result of an invoice, and a Finance Manager's hold or reject. */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { decision, document_, reason, result, run, unread } from "../fixtures";
import { ADMIN, CLERK, hold, MANAGER, open, refuse, reply, requests } from "../testing";

function show(answer: unknown, me = MANAGER, doc: unknown = document_()) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, doc);
  reply("GET result", 200, answer);
  open("/documents/inv-1/result");
}
const text = () => document.body.textContent;
const button = (name: string) => screen.queryByRole("button", { name });

test("the outcome, every reason, the quantities and the policy version are shown", async () => {
  const reasons = [
    reason("Line 1: 120 invoiced, but only 100 accepted."),
    reason("The vendor hasn't been confirmed by a person yet.", {
      outcome: "NEEDS_REVIEW", rule: null, code: "vendor_unconfirmed", line: null,
    }),
  ];
  show(result({ run: run({ reasons }) }));
  await screen.findByText("Line 1: 120 invoiced, but only 100 accepted.");
  expect(screen.getByText("The vendor hasn't been confirmed by a person yet.")).toBeTruthy();
  const row = within(screen.getByText("Ball bearing").closest("tr")!);
  expect(row.getByText("100 of 120")).toBeTruthy();
  expect(row.getAllByText("₹8,500.00")).toHaveLength(2);
  expect(text()).toContain("Policy version 3");
  expect(text()).toContain("Not checked yet: totals, the same invoice sent twice");
  expect(text()).not.toMatch(/MISMATCH|QTY_VS|TOTALS|DUPLICATE|vendor_unconfirmed/);
});

test("a case that closed by itself says why, and nothing reads as approved", async () => {
  const closed = { ...result().case!, status: "closed" as const, closed_because: ["vendor_unconfirmed"] };
  show(result({ run: run({ outcome: "MATCHED", reasons: [] }), case: closed }));
  await screen.findByText(/closed by itself.*the vendor wasn't confirmed.*Nobody has cleared it/);
  expect(text()).not.toMatch(/approved/i);
  expect(button("Hold")).toBeNull();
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
  await screen.findByText("₹9,00,71,99,25,47,40,993.01");
});

test.each([
  ["MATCHED", "Matched, ready to clear"],
  ["MATCHED_WITHIN_TOLERANCE", "Matched within the limits, ready to clear"],
] as const)("%s never reads as approved", async (outcome, words) => {
  show(result({ run: run({ outcome, reasons: [] }), case: null }));
  await screen.findByText(words);
  expect(text()).not.toMatch(/approved/i);
  expect(button("Hold")).toBeNull();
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

test.each([["a clerk", CLERK], ["an admin", ADMIN]])("%s can't hold or reject", async (_, me) => {
  show(result(), me);
  await screen.findByText(/Only a Finance Manager can hold or reject/);
  expect(button("Hold")).toBeNull();
  expect(button("Reject")).toBeNull();
  expect(screen.queryByRole("textbox")).toBeNull();
});

test("a Finance Manager holds an invoice, with a reason", async () => {
  show(result());
  await userEvent.click(await screen.findByRole("button", { name: "Hold" }));
  await screen.findByText("Write a reason first");
  expect(requests("POST decisions")).toHaveLength(0);

  await userEvent.type(screen.getByLabelText(/Reason/), "  Asked the vendor ");
  reply("POST decisions", 201, decision());
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result({ decisions: [decision()] }));
  await userEvent.click(button("Hold")!);
  await screen.findByText(/On hold/);
  expect(screen.getByText("Asked the vendor")).toBeTruthy();
  expect(await requests("POST decisions")[0]!.json()).toEqual({
    run_id: "run-1", decision: "hold", reason: "Asked the vendor",
  });
  expect(button("Hold")).toBeNull(); // this same result is already on hold
  expect(button("Reject")).toBeTruthy();
});

test("clicks faster than the page can switch the button off send one decision", async () => {
  show(result());
  await userEvent.type(await screen.findByLabelText(/Reason/), "Too many");
  const send = hold("POST decisions");
  act(() => {
    for (let n = 0; n < 3; n++) button("Hold")!.click();
  });
  await send(201, decision());
  expect(requests("POST decisions")).toHaveLength(1);
});

test("a rejected invoice can't be decided again", async () => {
  const rejected = decision({ decision: "reject" });
  show(result({ case: { ...result().case!, status: "decided" }, decisions: [rejected] }));
  await screen.findByText(/^Rejected/);
  expect(button("Reject")).toBeNull();
});

test("409: a newer result is shown, and the decision isn't sent again by itself", async () => {
  show(result());
  await userEvent.type(await screen.findByLabelText(/Reason/), "Too many");
  refuse("POST decisions", 409, "newer_result", "This invoice was checked again. Look at the result");
  reply("GET inv-1", 200, document_());
  const sendNewer = hold("GET result");
  await userEvent.click(button("Reject")!);

  await screen.findByText(/was checked again.*Nothing was saved/);
  expect((button("Reject") as HTMLButtonElement).disabled).toBe(true); // until the new one is here
  await sendNewer(200, result({ run: run({ id: "run-2", reasons: [reason("Line 1: a new reason.")] }) }));
  await screen.findByText("Line 1: a new reason.");
  expect(requests("POST decisions")).toHaveLength(1);
  expect(screen.getByLabelText<HTMLTextAreaElement>(/Reason/).value).toBe("Too many");

  reply("POST decisions", 201, decision({ decision: "reject", run_id: "run-2" }));
  await userEvent.click(button("Reject")!);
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
