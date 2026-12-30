/** Home: what waits for whom (PRD §3 no. 10). */
import { screen, within } from "@testing-library/react";
import { expect, test } from "vitest";
import { home, listed, steps } from "../fixtures";
import { ADMIN, CLERK, MANAGER, open, reply } from "../testing";

const FULL = home({
  total: 48,
  steps: steps({
    check_values: 7, clear: 6, missing_document: 4, unread: 1, decide: 9, confirm_vendor: 2,
    on_hold: 2, supplier: 5, reading: 2, decided: 10,
  }),
  problems: [
    { problems: ["value"], count: 8 },
    { problems: ["price"], count: 4 },
    { problems: ["sums", "other"], count: 2 },
  ],
  oldest: [
    listed({ id: "a", document_number: "A-1", problem: "price", outcome: "MISMATCH", total: "100", currency: "INR" }),
    listed({ id: "b", document_number: "B-2", outcome: "MATCHED", step: "clear", acts: "ap_executive" }),
  ],
  stopped: {
    count: 29,
    totals: [{ currency: "INR", amount: "842316" }, { currency: "USD", amount: "12.5" }],
    without_total: 3,
  },
  sheet: { needs_choice: 1, not_written: 2 },
});
const to = (link: HTMLElement) =>
  [...new URL(link.getAttribute("href")!, "http://x").searchParams].map((each) => each.join("="));

async function show(me: object, data: unknown) {
  reply("GET me", 200, me);
  reply("GET home", 200, data);
  open();
  await screen.findByRole("heading", { level: 2, name: /invoices|Three steps/ }).catch(() => null);
}

test("an AP Executive sees four numbers, and each opens its list", async () => {
  await show(CLERK, FULL);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("18 invoices need the AP team");
  const cards = within(screen.getByRole("list", { name: "Waiting for your role" })).getAllByRole("link");
  expect(cards.map((card) => card.textContent)).toEqual([
    "Ready to clear6Everything agrees",
    "Values to check7Mizan isn't sure of a value",
    "Order or receipt missing4Upload it, or ask for it",
    "Couldn't be read1Retry, or upload a clearer copy",
  ]);
  expect(to(cards[0]!)).toEqual(["type=invoice", "acts=ap_executive", "step=clear", "sort=oldest"]);
  expect(to(screen.getByRole("link", { name: "See all" }))).toEqual([
    "type=invoice", "acts=ap_executive", "sort=oldest",
  ]);
});

test("a Finance Manager sees three, and what they decide first", async () => {
  await show(MANAGER, FULL);
  expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("9 invoices need a decision");
  const cards = within(screen.getByRole("list", { name: "Waiting for your role" })).getAllByRole("link");
  expect(cards.map((card) => card.textContent)).toEqual([
    "Needs a decision9Approve, hold or reject",
    "Vendor to confirm2Invoices from a new vendor",
    "On hold2A person stopped these",
  ]);
  const row = screen.getByRole("link", { name: "A-1" });
  expect(row.getAttribute("href")).toBe("/documents/a/result");
  expect(row.closest("tr")!.textContent).toContain("Price differs from the order₹100.00");
  expect(screen.getByRole("link", { name: "B-2" }).closest("tr")!.textContent).toContain("Ready to clear");
});

test("the rest is for everyone, also for an Admin", async () => {
  await show(ADMIN, FULL);
  expect(screen.queryByRole("list", { name: "Waiting for your role" })).toBeNull();
  expect(screen.queryByRole("heading", { name: "Your oldest invoices" })).toBeNull();
  expect(to(screen.getByRole("link", { name: "A value must be checked8" }))).toContain("problem=value");
  expect(to(screen.getByRole("link", { name: "Other2" }))).toEqual([
    "type=invoice", "problem=sums", "problem=other", "sort=oldest",
  ]);
  screen.getByRole("heading", { name: "All 48 invoices, by who acts next" });
  for (const [name, count] of [["AP Executive", 18], ["Finance Manager", 13], ["Supplier", 5], ["No action needed", 12]]) {
    expect(screen.getByRole("region", { name: `${name}` }).querySelector("h3")!.textContent).toBe(`${name}${count}`);
  }
  expect(to(screen.getByRole("link", { name: "Decided10" }))).toContain("step=decided");
  expect(document.body.textContent).toContain(
    "₹8,42,316.00 and USD 12.50 on 29 stopped invoices, 3 of them without a certain total",
  );
  expect(document.body.textContent).not.toMatch(/saved/i);
  expect(to(screen.getByRole("link", { name: "1 conflict needs a choice" }))).toContain("sheet=needs_choice");
  expect(to(screen.getByRole("link", { name: "2 decisions not written yet" }))).toContain("sheet=not_written");
});

test("no tracker, no card about the sheet", async () => {
  await show(CLERK, { ...FULL, sheet: null });
  expect(screen.queryByText("Google Sheet")).toBeNull();
});

test("without invoices there are three first steps, not a page of zeros", async () => {
  await show(CLERK, home());
  await screen.findByText("Upload the first documents");
  expect(screen.getAllByRole("listitem").length).toBeGreaterThanOrEqual(3);
  expect(screen.queryByText("0")).toBeNull();
});

test("if one part can't be loaded, the rest stays", async () => {
  await show(MANAGER, { ...FULL, oldest: null, sheet: null, failed: ["oldest", "sheet"] });
  expect(screen.getAllByText(/This part couldn't be loaded/)).toHaveLength(2);
  screen.getByRole("link", { name: "A value must be checked8" });
});
