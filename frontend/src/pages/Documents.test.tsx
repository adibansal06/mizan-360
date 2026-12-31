/** The list of documents, and the upload screen (PRD §3 nos. 1 and 11). */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { counts, listed, steps, unread } from "../fixtures";
import { ADMIN, browser, CLERK, MANAGER, open, refuse, reply, requests } from "../testing";

const list = (items: unknown[], next_cursor: string | null = null) => ({
  items,
  next_cursor,
  total: items.length,
});
const asked = (n = -1) => new URL(requests("GET documents").at(n)!.url).searchParams;
const click = async (role: string, name: string | RegExp) =>
  userEvent.click(await screen.findByRole(role, { name }));

// --- The list ---

test("the list shows each document, and a row opens it", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, list([listed({ outcome: null, vendor: "Linked Ltd.", step: "reading" })]));
  open("/documents");
  const row = within((await screen.findByText("UB-7724")).closest("tr")!);
  expect(row.getByText("Linked Ltd.")).toBeTruthy();
  expect(row.getByText("Invoice")).toBeTruthy();
  expect(row.getByText("Read")).toBeTruthy();
  expect(row.getByText("LL").getAttribute("aria-hidden")).toBe("true");

  await click("link", "UB-7724");
  expect(browser.url).toBe("/documents/inv-1");
});

test("an invoice with a result opens its result, and says what stops it", async () => {
  reply("GET me", 200, MANAGER);
  const row = { outcome: "MISMATCH", problem: "price", order_number: "PO-7", total: "56817", currency: "INR" } as const;
  reply("GET documents", 200, list([listed(row)]));
  open("/documents?type=invoice");
  const link = await screen.findByRole("link", { name: "UB-7724" });
  expect(link.getAttribute("href")).toBe("/documents/inv-1/result");
  const shown = link.closest("tr")!.textContent;
  for (const text of ["₹56,817.00", "PO-7", "Mismatch", "Price differs from the order", "27 Dec"]) {
    expect(shown).toContain(text);
  }
});

test("the filters are sent to the server, and start again on the first page", async () => {
  reply("GET me", 200, CLERK);
  reply("GET vendors", 200, { items: [{ id: "v-1", name: "Beta" }, { id: "v-2", name: null }] });
  for (let n = 0; n < 9; n++) reply("GET documents", 200, list([listed()]));
  open("/documents?cursor=page-2&type=goods_receipt");
  await userEvent.type(await screen.findByLabelText("Search", { selector: "input" }), " bearings {Enter}");
  await waitFor(() => expect(asked().get("q")).toBe("bearings"));
  expect(asked().get("cursor")).toBeNull();
  await screen.findByRole("option", { name: "Beta" });
  const vendors = screen.getByLabelText("Vendor");
  expect(within(vendors).getAllByRole("option").map((each) => each.textContent)).toEqual([
    "All vendors", "Beta", "Name not read", "Vendor not known",
  ]);
  await userEvent.selectOptions(vendors, "Vendor not known");
  await waitFor(() => expect(asked().get("vendor_id")).toBe("none"));
  await userEvent.selectOptions(screen.getByLabelText("State"), "Values to check");
  await waitFor(() => expect(asked().get("status")).toBe("needs_review"));
  await userEvent.selectOptions(screen.getByLabelText("Sort by"), "Vendor, A to Z");
  await waitFor(() => expect(asked().get("sort")).toBe("vendor"));
  expect(browser.url).toBe(
    "/documents?type=goods_receipt&q=bearings&vendor=none&status=needs_review&sort=vendor",
  );
  await click("button", "Clear filters");
  expect(browser.url).toBe("/documents?type=goods_receipt&sort=vendor");
  expect(screen.queryByRole("button", { name: "Clear filters" })).toBeNull();
});

test("the tabs count, keep what they share and drop the rest", async () => {
  reply("GET me", 200, MANAGER);
  for (let n = 0; n < 5; n++) reply("GET documents", 200, list([listed()]));
  open("/documents?type=invoice&q=x&vendor=v-1&sort=oldest&acts=finance_manager&step=decide&problem=price");
  const tab = async (name: RegExp) => screen.findByRole("link", { name });
  await screen.findByRole("link", { name: /^Purchase orders.*3$/ });
  expect((await tab(/^Invoices/)).getAttribute("aria-current")).toBe("page");
  expect(screen.queryByRole("link", { name: /Credit/ })).toBeNull();
  await click("link", /^Purchase orders/);
  const to = new URL(browser.url, "http://x").searchParams;
  expect(Object.fromEntries(to)).toEqual({ type: "purchase_order", q: "x", vendor: "v-1", sort: "oldest" });
  expect(screen.queryByLabelText("Who acts next")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("State"), "Couldn't be read");
  await click("link", /^Goods receipts/);
  expect(browser.url).toContain("status=failed"); // this tab has it too
  await click("link", /^Invoices/);
  expect(browser.url).not.toContain("status");
});

test("who acts next, and the steps of that person", async () => {
  reply("GET me", 200, MANAGER);
  for (let n = 0; n < 5; n++) reply("GET documents", 200, list([listed(), listed({ id: "b" })]));
  const steps_ = steps({ decide: 9, confirm_vendor: 2, on_hold: 2, clear: 5 });
  for (let n = 0; n < 5; n++) reply("GET counts", 200, counts({ steps: steps_ }));
  open("/documents?type=invoice");
  await userEvent.selectOptions(await screen.findByLabelText("Who acts next"), "Finance Manager");
  const group = within(await screen.findByRole("group", { name: "Next step" }));
  expect(group.getAllByRole("button").map((each) => each.textContent)).toEqual([
    "All 13", "Needs a decision 9", "Vendor to confirm 2", "On hold 2",
  ]);
  await click("button", "Needs a decision 9");
  await waitFor(() => expect([asked().get("acts"), asked().get("step")]).toEqual(["finance_manager", "decide"]));
  expect(screen.getByRole("button", { name: "Needs a decision 9" }).getAttribute("aria-pressed")).toBe("true");
  await screen.findByText("2 invoices need a decision");
  await userEvent.selectOptions(screen.getByLabelText("Problem"), "Price differs from the order");
  await waitFor(() => expect(asked().getAll("problem")).toEqual(["price"]));
  await screen.findByText("2 of 4 invoices");
});

test("the last bar on Home stands for several problems", async () => {
  reply("GET me", 200, MANAGER);
  reply("GET documents", 200, list([listed()]));
  open("/documents?type=invoice&problem=sums&problem=other");
  await screen.findByText("UB-7724");
  expect(asked().getAll("problem")).toEqual(["sums", "other"]);
  expect(screen.getByLabelText<HTMLSelectElement>("Problem").selectedOptions[0]!.textContent).toMatch(/Several/);
});

test("an old link still works, and its filter can be removed", async () => {
  reply("GET me", 200, CLERK);
  for (let n = 0; n < 3; n++) reply("GET documents", 200, list([listed()]));
  open("/documents?type=invoice&status=failed&outcome=MISMATCH");
  await screen.findByText("UB-7724");
  expect([asked().get("status"), asked().get("outcome")]).toEqual(["failed", "MISMATCH"]);
  await click("button", /^State: Couldn't be read/);
  expect(browser.url).toBe("/documents?type=invoice&outcome=MISMATCH");
  await click("button", /^Result: Mismatch/);
  expect(browser.url).toBe("/documents?type=invoice");
});

test("a link from Ask Mizan shows its order and its days, and each can be removed", async () => {
  reply("GET me", 200, MANAGER);
  for (let n = 0; n < 5; n++) reply("GET documents", 200, list([listed()]));
  open("/documents?order=PO-7&uploaded_from=2026-12-01&uploaded_to=2026-12-31&dated_from=2026-11-05&dated_to=broken");
  await click("button", /^Uploaded from 1 Dec 2026 to 31 Dec 2026/);
  await waitFor(() => expect(asked().get("uploaded_to")).toBeNull());
  expect(asked().get("uploaded_from")).toBeNull();
  expect(asked().get("doc_type")).toBe("invoice");
  expect(asked().get("order_number")).toBe("PO-7");
  expect(asked().get("dated_from")).toBe("2026-11-05");
  expect(asked().get("dated_to")).toBeNull(); // a broken link must not break the page
  await click("button", /^Date on the invoice: from 5 Nov 2026/);
  await click("button", /^Order: PO-7/);
  await waitFor(() => expect(asked().get("order_number")).toBeNull());
});

test("the list asks again until a new invoice has its result", async () => {
  reply("GET me", 200, CLERK);
  const created_at = new Date().toISOString();
  reply("GET documents", 200, list([listed({ created_at, outcome: null })]));
  reply("GET documents", 200, list([listed({ created_at, outcome: "MATCHED" })]));
  open("/documents");
  await waitFor(
    () => expect(screen.getByText("Matched, ready to clear")).toBeTruthy(),
    { timeout: 4000 },
  );
});

test("paging goes forward and back", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, list([listed()], "page-2"));
  open("/documents");
  await screen.findByText("UB-7724");
  expect(screen.queryByRole("button", { name: "Previous" })).toBeNull();

  reply("GET documents", 200, list([listed({ id: "inv-9", document_number: "OLD-9" })]));
  await click("button", "Next");
  await screen.findByText("OLD-9");
  expect(asked().get("cursor")).toBe("page-2");
  expect(screen.queryByRole("button", { name: "Next" })).toBeNull();

  reply("GET documents", 200, list([listed()], "page-2"));
  await click("button", "Previous");
  await screen.findByText("UB-7724");
  expect(asked().get("cursor")).toBeNull();
});

test("an empty list says whether there are no documents, or none that match", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, list([]));
  open("/documents");
  await screen.findByText(/No documents yet/);
  reply("GET documents", 200, list([]));
  browser.go("/documents?q=nothing");
  await screen.findByText(/No document matches/);
  reply("GET documents", 200, list([listed()]));
  await click("button", "Clear filters");
  await screen.findByText("UB-7724");
});

test("the list updates while a document is being read, then stops asking", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, list([listed({ status: "processing", document_number: null, outcome: null })]));
  reply("GET documents", 200, list([listed()]));
  open("/documents");
  await screen.findByText("Being read");
  await screen.findByText("UB-7724");
  await new Promise((resolve) => setTimeout(resolve, 2500));
  expect(requests("GET documents")).toHaveLength(2);
}, 10_000);

// --- Upload ---

const uploaded = (changes: object, more: object = {}) => ({
  document: listed({ status: "uploaded", document_number: null, ...changes }),
  already_uploaded: false,
  type_mismatch: false,
  requested_type: "invoice",
  ...more,
});

/** Vitest can't send jsdom's files, so the form sends their names. Chrome sends the real ones. */
class FormOfNames extends URLSearchParams {
  append(name: string, value: string | File) {
    super.append(name, typeof value === "string" ? value : value.name);
  }
}

async function chooseFiles(...names: string[]) {
  vi.stubGlobal("FormData", FormOfNames);
  const files = names.map((name) => new File(["%PDF-1.7"], name, { type: "application/pdf" }));
  await userEvent.selectOptions(await screen.findByLabelText("Document type"), "Invoice");
  await userEvent.upload(screen.getByLabelText("Files (PDF, JPG or PNG)"), files);
}
const resultOf = async (name: string) =>
  within((await screen.findByText(name)).closest<HTMLElement>("li")!);

test("each file gets its own result", async () => {
  reply("GET me", 200, CLERK);
  reply("POST documents", 202, uploaded({ id: "new", file_name: "new.pdf" }));
  reply("POST documents", 200, uploaded({ id: "old", status: "extracted" }, { already_uploaded: true }));
  refuse("POST documents", 415, "unsupported_file", "This file isn't a PDF, JPG or PNG");
  reply("GET new", 200, unread({ id: "new", status: "failed", failure_reason: "ai_not_configured" }));
  open("/upload");
  await chooseFiles("new.pdf", "old.pdf", "fake.pdf");
  await click("button", "Upload 3 files");

  await (await resultOf("new.pdf")).findByText(/AI reading isn't set up yet/);
  const old = await resultOf("old.pdf");
  await old.findByText(/Already uploaded/);
  expect(old.getByRole("link").getAttribute("href")).toBe("/documents/old");
  expect((await (await resultOf("fake.pdf")).findByRole("alert")).textContent).toBe(
    "This file isn't a PDF, JPG or PNG",
  );
  const sent = await Promise.all(requests("POST documents").map((request) => request.text()));
  expect(sent).toEqual(
    ["new", "old", "fake"].map((name) => `doc_type=invoice&file=${name}.pdf`),
  );
});

test("a file that is already there as another type says so", async () => {
  reply("GET me", 200, CLERK);
  reply(
    "POST documents",
    200,
    uploaded(
      { id: "po", status: "extracted", doc_type: "purchase_order" },
      { already_uploaded: true, type_mismatch: true },
    ),
  );
  open("/upload");
  await chooseFiles("po.pdf");
  await click("button", "Upload 1 file");
  const row = await resultOf("po.pdf");
  await row.findByText(/Already uploaded as a purchase order, not as an invoice/);
});

test("the type question is asked beside the file", async () => {
  reply("GET me", 200, CLERK);
  reply("POST documents", 202, uploaded({ id: "odd" }));
  reply(
    "GET odd",
    200,
    unread({
      id: "odd",
      status: "needs_review",
      detected_type: "purchase_order",
      type_mismatch: true,
    }),
  );
  open("/upload");
  await chooseFiles("odd.pdf");
  await click("button", "Upload 1 file");
  const row = await resultOf("odd.pdf");
  await row.findByText(/uploaded as an invoice, but it looks like a purchase order/);

  reply("POST type", 202, listed({ id: "odd", doc_type: "purchase_order" }));
  reply("GET odd", 200, unread({ id: "odd", doc_type: "purchase_order", status: "extracted" }));
  await userEvent.click(row.getByRole("button", { name: "It is a purchase order" }));
  await waitFor(() => expect(row.queryByRole("button")).toBeNull());
  expect(await requests("POST type")[0]!.json()).toEqual({ doc_type: "purchase_order" });
});

test("an admin can read documents but isn't offered an upload", async () => {
  reply("GET me", 200, ADMIN);
  reply("GET documents", 200, list([]));
  open("/documents");
  await screen.findByText(/No documents yet/);
  expect(screen.queryByRole("link", { name: /upload/i })).toBeNull();
});

test("the upload page asks for made-up documents only", async () => {
  reply("GET me", 200, CLERK);
  open("/upload");
  await screen.findByText("Demo: use only made-up documents.");
});

test("ready to clear and cleared look clearly different", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, {
    items: [
      listed({ id: "a", outcome: "MATCHED" }),
      listed({ id: "b", outcome: "MATCHED", decision: "cleared" }),
      listed({ id: "c", outcome: "MISMATCH", decision: "hold" }),
    ],
    next_cursor: null,
    total: 3,
  });
  open("/documents");
  const ready = await screen.findByText("Matched, ready to clear", { selector: "span" });
  const cleared = screen.getByText("Cleared", { selector: "span" });
  expect(ready.className).not.toBe(cleared.className);
  expect(cleared.closest("tr")!.textContent).toContain("Matched");
  expect(cleared.closest("tr")!.textContent).not.toContain("ready to clear");
  // Grey, as on Home and on the invoice.
  expect(screen.getByText("On hold", { selector: "span" }).className).toContain("bg-grybg");
});

test("an order number never breaks over two lines", async () => {
  reply("GET me", 200, CLERK);
  const items = [listed({ order_number: "NIS-PO-2369" })];
  reply("GET documents", 200, { items, next_cursor: null, total: 1 });
  open("/documents?type=invoice");
  const orders = await screen.findAllByText("NIS-PO-2369"); // in its column, and on a phone
  expect(orders).toHaveLength(2);
  for (const order of orders) expect(order.className).toContain("whitespace-nowrap");
});
