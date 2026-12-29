/** The list of documents, and the upload screen (PRD §3 nos. 1 and 11). */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import { listed, unread } from "../fixtures";
import { ADMIN, browser, CLERK, open, refuse, reply, requests } from "../testing";

const list = (items: unknown[], next_cursor: string | null = null) => ({ items, next_cursor });
const asked = (n = -1) => new URL(requests("GET documents").at(n)!.url).searchParams;
const click = async (role: string, name: string | RegExp) =>
  userEvent.click(await screen.findByRole(role, { name }));

// --- The list ---

test("the list shows each document, and a row opens it", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, list([listed()]));
  open("/documents");
  const row = within((await screen.findByText("UB-7724")).closest("tr")!);
  expect(row.getByText("Udaharan Bearings")).toBeTruthy();
  expect(row.getByText("Invoice")).toBeTruthy();
  expect(row.getByText("Read")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /edit/i })).toBeNull();

  await click("link", "UB-7724");
  expect(browser.url).toBe("/documents/inv-1");
});

test("search and filters are sent to the server, and start again on the first page", async () => {
  reply("GET me", 200, CLERK);
  for (let n = 0; n < 4; n++) reply("GET documents", 200, list([listed()]));
  open("/documents?cursor=page-2");
  await userEvent.type(await screen.findByLabelText("Search"), " bearings {Enter}");
  await waitFor(() => expect(asked().get("q")).toBe("bearings"));
  expect(asked().get("cursor")).toBeNull();
  await userEvent.selectOptions(screen.getByLabelText("Type"), "Goods receipt");
  await waitFor(() => expect(asked().get("doc_type")).toBe("goods_receipt"));
  await userEvent.selectOptions(screen.getByLabelText("Status"), "Needs review");
  await waitFor(() => expect(asked().get("status")).toBe("needs_review"));
  expect([asked().get("q"), asked().get("doc_type")]).toEqual(["bearings", "goods_receipt"]);
});

test("the newest result is a badge, and it can be filtered", async () => {
  reply("GET me", 200, CLERK);
  const order = listed({ id: "po-1", doc_type: "purchase_order", document_number: "PO-1", outcome: null });
  reply("GET documents", 200, list([listed({ outcome: "MATCHED" }), order]));
  open("/documents");
  const row = (number: string) => within(screen.getByText(number).closest("tr")!);
  await screen.findByText("UB-7724");
  expect(row("UB-7724").getByText("Matched, ready to clear")).toBeTruthy();
  expect(row("PO-1").getAllByText("—")).toBeTruthy();
  expect(document.body.textContent).not.toMatch(/approved/i);
  reply("GET documents", 200, list([]));
  await userEvent.selectOptions(screen.getByLabelText("Result"), "Mismatch");
  await waitFor(() => expect(asked().get("outcome")).toBe("MISMATCH"));
  expect(browser.url).toBe("/documents?outcome=MISMATCH");
});

test("the list asks again until a new invoice has its result", async () => {
  reply("GET me", 200, CLERK);
  const created_at = new Date().toISOString();
  reply("GET documents", 200, list([listed({ created_at, outcome: null })]));
  reply("GET documents", 200, list([listed({ created_at, outcome: "MATCHED" })]));
  open("/documents");
  await waitFor(
    () => expect(screen.getAllByText("Matched, ready to clear")).toHaveLength(2), // and the filter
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
  await click("button", "Clear search and filters");
  await screen.findByText("UB-7724");
});

test("the list updates while a document is being read, then stops asking", async () => {
  reply("GET me", 200, CLERK);
  reply("GET documents", 200, list([listed({ status: "processing", document_number: null })]));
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
  });
  open("/documents");
  const ready = await screen.findByText("Matched, ready to clear", { selector: "span" });
  const cleared = screen.getByText("Cleared", { selector: "span" });
  expect(ready.className).not.toBe(cleared.className);
  expect(cleared.closest("tr")!.textContent).toContain("Matched");
  expect(cleared.closest("tr")!.textContent).not.toContain("ready to clear");
  expect(screen.getByText("On hold", { selector: "span" })).toBeTruthy();
});
