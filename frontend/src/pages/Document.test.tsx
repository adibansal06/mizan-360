/** One document, and what the user sees when it couldn't be read (PRD §3b, G3 to G7). */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, test, vi } from "vitest";
import { cell, document_, field, listed, unread } from "../fixtures";
import { ADMIN, CLERK, MANAGER, open, refuse, reply, requests, respond } from "../testing";

const png = () => new Response("picture", { headers: { "Content-Type": "image/png" } });
const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => "blob:page");
  URL.revokeObjectURL = vi.fn();
});

function show(document: unknown, me = CLERK) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, document);
  respond("GET image", png());
  open("/documents/inv-1");
}

test("the page image stands beside the fields, each with its value, page and evidence", async () => {
  show(
    document_({
      fields: [
        field("document_number", "UB-7724"),
        field("document_date", "2026-08-26", { raw_text: "26/08/2026", evidence: "Date 26/08/2026" }),
        field("currency", "INR"),
        field("grand_total", "9007199254740993.01", { page: 2, evidence: "Total 9007199254740993.01" }),
      ],
    }),
  );
  await screen.findByRole("img", { name: "Page 1 of 2" });
  const total = within(screen.getByText("Grand total").closest<HTMLElement>("[data-field]")!);
  expect(total.getByText("₹9,00,71,99,25,47,40,993.01")).toBeTruthy(); // exact, never a JS number
  expect(total.getByText(/Total 9007199254740993\.01/)).toBeTruthy();
  expect(screen.getByText("26 Aug 2026")).toBeTruthy();
  expect(screen.queryByText(/must check/)).toBeNull();
  expect(screen.queryByRole("textbox")).toBeNull(); // read only

  respond("GET image", png());
  await userEvent.click(total.getByRole("button", { name: "Page 2" }));
  await screen.findByRole("img", { name: "Page 2 of 2" });
  expect(requests("GET image")[1]!.url).toContain("/pages/2/image");
});

test("G7: a value that needs a check says why, in plain words", async () => {
  show(
    document_({
      status: "needs_review",
      fields: [
        field("vendor_gstin", null, { needs_check: true }),
        field("document_date", null, {
          raw_text: "05/09/2026", page: 1, evidence: "05/09/2026", confidence: "low",
          problem: "ambiguous_date", needs_check: true,
        }),
        field("due_date", null),
      ],
      lines: [
        {
          kind: "line", position: 1, page: 1, evidence: "BR-6205 120 8,500.00",
          cells: {
            item_code: cell("BR-6205"),
            qty: cell("120", { confidence: "plausible", problem: "wrong_column", needs_check: true }),
            unit_price: cell("8500.00"),
          },
        },
      ],
    }),
  );
  await screen.findByText(/3 values still need checking/);
  const missing = within(screen.getByText("Supplier GSTIN").closest<HTMLElement>("[data-field]")!);
  expect(missing.getByText(/not found on the document/i)).toBeTruthy();
  const date = within(screen.getByText("Date").closest<HTMLElement>("[data-field]")!);
  expect(date.getByText("05/09/2026")).toBeTruthy(); // as printed, not a guess
  expect(date.getByText(/could be read in two ways/)).toBeTruthy();
  expect(screen.getByText(/Quantity, row 1: .*another column/)).toBeTruthy();
  expect(document.body.textContent).not.toMatch(/ambiguous_date|wrong_column|not_present/);
});

test("text from a document is never treated as HTML", async () => {
  const text = '<img src=x onerror="alert(1)"><b>Vendor</b>';
  show(document_({ vendor_name: text, fields: [field("vendor_name", text)] }));
  expect((await screen.findAllByText(text)).length).toBeGreaterThan(0);
  expect(document.querySelector("b, img[src=x]")).toBeNull();
});

const SAFE = "Your file is safe";
test.each([
  ["G3", "ai_unavailable", "Couldn't read this automatically. Your file is safe", true],
  ["G4", "budget_exceeded", "AI budget reached", true],
  ["G5", "schema", "Couldn't read this automatically. Your file is safe", true],
  ["G6", "worker_crashed", SAFE, true],
  ["no key", "ai_not_configured", "AI reading isn't set up yet. Your file is safe", true],
  ["a fault of ours", "internal_error", SAFE, true],
  ["G8", "unreadable_scan", "This scan can't be read. It may be blurred or damaged. Upload a clearer copy.", false],
  ["slow OCR", "scan_failed", "Reading this scan took too long or stopped", true],
  ["an old scan", "no_text_layer", "Mizan can read scans now", true],
  ["a damaged file", "damaged_file", "Upload a fresh copy", false],
] as const)("%s: %s is explained in plain words", async (_, failure_reason, words, retry) => {
  show(unread({ status: "failed", failure_reason }));
  await screen.findByText(new RegExp(words));
  expect(screen.queryAllByRole("button", { name: "Retry" })).toHaveLength(retry ? 1 : 0);
  expect(screen.getByRole("button", { name: "Download the file" })).toBeTruthy();
  expect(document.body.textContent).not.toContain(failure_reason);
});

test("G4: with no AI budget, the rest is said to still work", async () => {
  show(unread({ status: "failed", failure_reason: "budget_exceeded" }));
  await screen.findByText(/Matching, decisions and existing results still work/);
});

test("Retry reads it again, and the page asks the server until that is done", async () => {
  show(unread({ status: "failed", failure_reason: "ai_unavailable" }));
  reply("POST retry", 202, listed({ status: "uploaded" }));
  reply("GET inv-1", 200, unread({ status: "uploaded" }));
  reply("GET inv-1", 200, unread({ status: "processing" }));
  reply("GET inv-1", 200, document_({ check_status: "waiting" }));
  reply("GET inv-1", 200, document_());
  for (let n = 0; n < 4; n++) respond("GET image", png());
  await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
  await screen.findByText(/Waiting to be read/);
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
  await screen.findByText(/Being read/);
  await screen.findByText(/Being compared/);
  await waitFor(() => expect(screen.queryByText(/Being compared/)).toBeNull());
  await wait(2500);
  expect(requests("GET inv-1")).toHaveLength(5); // finished, so it no longer asks
}, 15_000);

test("a failed check keeps what was read, and can be retried", async () => {
  show(document_({ check_status: "failed" }));
  await screen.findByText(/Couldn't compare/);
  expect(screen.getAllByText("UB-7724").length).toBeGreaterThan(0);
  refuse("POST retry", 409, "not_failed", "This document isn't marked as failed");
  reply("GET inv-1", 200, document_()); // someone else retried it
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  await waitFor(() => expect(screen.queryByText(/Couldn't compare/)).toBeNull());
  expect(requests("POST retry")).toHaveLength(1);
});

test("an admin sees the failure but isn't offered Retry", async () => {
  show(unread({ status: "failed", failure_reason: "ai_unavailable" }), ADMIN);
  await screen.findByText(/Couldn't read this automatically/);
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
});

test("a scanned page is named, so that more values to check are no surprise", async () => {
  show(document_({ scanned_pages: [2, 3], status: "needs_review" }));
  expect(await screen.findByText(/Pages 2, 3 are scans.*two separate ways/)).toBeTruthy();
});

test("a page that Mizan turned is named", async () => {
  const turned_pages = [{ page_no: 1, degrees: 90 as const }, { page_no: 3, degrees: 180 as const }];
  show(document_({ scanned_pages: [1, 2, 3], turned_pages, status: "needs_review" }));
  await screen.findByText("Page 1 was scanned sideways, so Mizan turned it.");
  await screen.findByText("Page 3 was scanned upside down, so Mizan turned it.");
  expect(screen.queryByText(/Page 2 was scanned/)).toBeNull();
});

test("a page without a picture says so, and the fields still show", async () => {
  reply("GET me", 200, CLERK);
  reply("GET inv-1", 200, document_({ unreadable_pages: [2] }));
  refuse("GET image", 404, "not_found", "Not found");
  open("/documents/inv-1");
  await screen.findByText(/no picture of this page/i);
  expect(screen.getByText(/Page 2 can't be read/)).toBeTruthy();
  expect(screen.getAllByText("UB-7724").length).toBeGreaterThan(0);
});

/** Opens a scan whose second page couldn't be read. */
async function openPage2(me: typeof CLERK, changes = {}) {
  show(document_({ page_count: 2, unreadable_pages: [2], version: 4, ...changes }), me);
  await screen.findByRole("img", { name: "Page 1 of 2" });
  expect(screen.queryByRole("button", { name: /as blank/ })).toBeNull(); // not before it is seen
  respond("GET image", png());
  await userEvent.click(screen.getByRole("button", { name: "Next page" }));
  await screen.findByRole("img", { name: "Page 2 of 2" });
}

test("a Finance Manager marks a page as blank, after seeing its picture", async () => {
  await openPage2(MANAGER);
  const button = screen.getByRole<HTMLButtonElement>("button", { name: "Mark page 2 as blank" });
  expect(button.disabled).toBe(true);
  await userEvent.click(screen.getByRole("checkbox"));
  reply("POST blank", 200, document_());
  const blank_pages = [{ page_no: 2, by: "Ravi Manager", at: "2026-12-28T10:00:00Z" }];
  reply("GET inv-1", 200, document_({ page_count: 2, blank_pages, version: 5 }));
  await userEvent.click(button);
  await screen.findByText(/Marked as blank by Ravi Manager/);
  expect(await requests("POST blank")[0]!.json()).toEqual({ version: 4 });
  expect(screen.queryByText(/couldn't be read/)).toBeNull();
});

test("a clerk reads who can mark it, and gets no button", async () => {
  await openPage2(CLERK);
  expect(screen.getByText(/A Finance Manager can mark this page/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /as blank/ })).toBeNull();
});

test.each([
  ["2", 2],
  ["9", 1],
  ["x", 1],
])("a link to page %s opens page %i", async (asked, opened) => {
  reply("GET me", 200, CLERK);
  reply("GET inv-1", 200, document_({ page_count: 2 }));
  respond("GET image", png());
  open(`/documents/inv-1?page=${asked}`);
  await screen.findByRole("img", { name: `Page ${opened} of 2` });
  expect(requests("GET image")[0]!.url).toContain(`/pages/${opened}/image`);
});
