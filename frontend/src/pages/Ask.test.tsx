/** Ask Mizan on the screen: plain text, links made by code, and no action without a click. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { components } from "../api/schema";
import { document_, emails, listed, result } from "../fixtures";
import { ADMIN, browser, CLERK, MANAGER, open, refuse, reply, requests } from "../testing";

type Schemas = components["schemas"];
type Question = Schemas["QuestionOut"];
type Filters = Schemas["ListFilters"];

const NO_FILTERS: Filters = {
  q: null, vendor_id: null, acts: null, step: null, problem: null, order_number: null,
  uploaded_from: null, uploaded_to: null, dated_from: null, dated_to: null, sort: null,
};
const ON_HOLD: Filters = { ...NO_FILTERS, step: "on_hold", sort: "newest" };

const source = (changes: Partial<Schemas["AnswerSource"]>): Schemas["AnswerSource"] => ({
  id: "I1", kind: "invoice", label: "K-1", filters: null, document_id: null, vendor_id: null,
  heading: null, ...changes,
});
const question = (changes: Partial<Question> = {}): Question => ({
  id: "q-1", conversation_id: "c-1", question: "Which are on hold?", state: "answered", error: null,
  asked_at: "2026-12-28T06:00:00Z", started_at: "2026-12-28T06:00:01Z",
  finished_at: "2026-12-28T06:00:05Z", steps: [{ said: "Looked for invoices", found: "1 invoice" }],
  sentences: [], left_out: 0, asked_back: null, choices: [], cannot: null,
  invoices: { rows: [], total: null, filters: null }, analyses: [], vendors: null, help: null,
  action: null, keyword_only: false, ...changes,
});
const row: Schemas["InvoiceRow"] = {
  document_id: "inv-1", number: "K-1", vendor: "Kalpanik Fasteners Pvt. Ltd.", total: "17818", currency: "INR",
  has_result: true, step: "on_hold", acts: "finance_manager", problem: "price",
  last_decision: { decision: "hold", decided_by: "Meera Shah", decided_at: "2026-12-28T06:00:00Z" },
};
const conversation = (...questions: Question[]) => ({ id: "c-1", questions });
const click = async (role: string, name: string | RegExp) =>
  userEvent.click(await screen.findByRole(role, { name }));
const body = async (call: string, n = -1) => (await requests(call).at(n)!.clone().json()) as unknown;
/** The one conversation that is open, for as many polls as a test can need. */
function talk(me: unknown, ...questions: Question[]) {
  reply("GET me", 200, me);
  for (let n = 0; n < 5; n++) reply("GET c-1", 200, conversation(...questions));
  open("/ask/c-1");
}

test("a suggested question is sent, and the address holds the conversation", async () => {
  reply("GET me", 200, CLERK);
  open("/ask");
  reply("POST questions", 202, question({ state: "waiting", started_at: null, steps: [] }));
  reply("GET c-1", 200, conversation(question({ state: "waiting", steps: [] })));
  reply("GET c-1", 200, conversation(question({ left_out: 1 })));
  await click("button", "Which invoices are waiting for me?");
  await waitFor(() => expect(browser.url).toBe("/ask/c-1"));
  expect(await body("POST questions")).toEqual({
    question: "Which invoices are waiting for me?",
    conversation_id: null,
  });
  expect(screen.getByRole("button", { name: "Ask" })).toHaveProperty("disabled", true);
  expect(await screen.findByText(/1 sentence of the AI was left out/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Ask" })).toHaveProperty("disabled", false);
});

test.each([[CLERK, true], [MANAGER, true], [ADMIN, false]])("the suggestions fit the role", async (me, forMe) => {
  reply("GET me", 200, me);
  open("/ask");
  await screen.findByRole("heading", { name: "Ask Mizan" });
  expect(screen.queryByRole("button", { name: /for me/ }) !== null).toBe(forMe);
  expect(screen.queryByRole("button", { name: /Draft an email/ }) !== null).toBe(forMe);
  expect(screen.getByRole("link", { name: "Ask Mizan" }).getAttribute("href")).toBe("/ask");
  expect(screen.getByText(/Please don't type personal or bank details/)).toBeTruthy();
});

test("sentences are plain text, and their sources are our own links", async () => {
  const attack = '<img src=x onerror=alert(1)> [pay](https://evil.example) **now**';
  talk(CLERK, question({
    sentences: [
      { text: attack, sources: [source({ id: "Q1", kind: "search", label: "this list", filters: ON_HOLD })] },
      { text: "K-1 is on hold.", sources: [source({ document_id: "inv-1" })] },
      {
        text: "The policy says so.",
        sources: [source({ id: "P1", kind: "policy", label: "Matching Policy v2, section 5", document_id: "p-1", heading: "5. Price" })],
      },
    ],
    invoices: { rows: [row], total: 1, filters: ON_HOLD },
  }));
  expect(await screen.findByText(attack)).toBeTruthy();
  expect(document.querySelector("img")).toBeNull();
  const to = (name: string) => screen.getByRole("link", { name }).getAttribute("href");
  expect(to("Open this list")).toBe("/documents?type=invoice&step=on_hold&sort=newest");
  expect(to("Invoice K-1")).toBe("/documents/inv-1/result");
  expect(to("Matching Policy v2, section 5")).toBe("/policies/p-1#section-5");
  expect(document.querySelector('a[href*="evil"]')).toBeNull();

  const list = within(screen.getByRole("region", { name: "The invoices" }));
  expect(list.getByText(/Kalpanik Fasteners Pvt\. Ltd\. Held by Meera Shah, 28 Dec/)).toBeTruthy();
  expect(list.getByText("On hold")).toBeTruthy();
  expect(list.getByText("₹17,818.00")).toBeTruthy();
  expect(screen.getByText(/The AI wrote the sentences\. Every number/)).toBeTruthy();
});

test("a list opens with every filter that it was counted with", async () => {
  const filters: Filters = {
    ...NO_FILTERS, vendor_id: "v-1", problem: ["price", "value"], order_number: "PO 7/A",
    uploaded_from: "2026-12-01", uploaded_to: "2026-12-31",
  };
  const link = source({ id: "Q1", kind: "search", label: "this list", filters });
  talk(CLERK, question({ sentences: [{ text: "Some.", sources: [link] }] }));
  reply("GET documents", 200, { items: [listed()], next_cursor: null, total: 1 });
  await click("link", "Open this list");
  await waitFor(() => expect(requests("GET documents").length).toBe(1));
  const asked = new URL(requests("GET documents")[0]!.url).searchParams;
  expect([...asked].filter(([name]) => name !== "limit").sort()).toEqual([
    ["doc_type", "invoice"], ["order_number", "PO 7/A"], ["problem", "price"], ["problem", "value"],
    ["sort", "newest"], ["uploaded_from", "2026-12-01"], ["uploaded_to", "2026-12-31"], ["vendor_id", "v-1"],
  ]);
});

test("the numbers of an analysis are bars that open their list", async () => {
  talk(CLERK, question({
    analyses: [{
      title: "Stopped invoices, by supplier", words: "7 of 12", change: null, opens: NO_FILTERS,
      bars: [
        { label: "Kalpanik", words: "6 stopped of 9", size: 1, few: false, opens: { ...NO_FILTERS, vendor_id: "v-1" } },
        { label: "Namuna", words: "1 stopped of 3", size: 0.2, few: true, opens: null },
      ],
      notes: ["Over all invoices in Mizan, whenever they were uploaded."],
    }],
  }));
  const link = await screen.findByRole("link", { name: "Kalpanik" });
  expect(link.getAttribute("href")).toBe("/documents?type=invoice&vendor=v-1");
  expect(screen.queryByRole("link", { name: "Namuna" })).toBeNull();
  expect(screen.getByText("few invoices")).toBeTruthy();
  expect(screen.getByText(/whenever they were uploaded/)).toBeTruthy();
});

test("help shows the steps, one button to a page, and who may do it", async () => {
  const help: Schemas["HelpOut"] = {
    topic: "decide", title: "Decide about a stopped invoice", steps: ["Open it.", 'Press "Review and confirm".'],
    allowed: false, who_may: "a Finance Manager", page: "/documents?type=invoice&step=decide",
    button: "Open invoices that need a decision",
  };
  talk(CLERK, question({ help }));
  const button = await screen.findByRole("link", { name: help.button });
  expect(button.getAttribute("href")).toBe(help.page);
  expect(screen.getByText(/Only a Finance Manager can do this\. Ask Mizan shows the way/)).toBeTruthy();
});

test("the vendors, with a link to the documents of each", async () => {
  const vendors: Schemas["VendorsFound"] = {
    total: 60,
    rows: [{ id: "v-1", name: "Kalpanik", is_confirmed: false, invoices: 1, stopped: 0, has_address: false }],
  };
  talk(ADMIN, question({ vendors }));
  const link = await screen.findByRole("link", { name: "Kalpanik" });
  expect(link.getAttribute("href")).toBe("/documents?type=invoice&vendor=v-1");
  expect(screen.getByText("1 invoice, 0 stopped. No email address")).toBeTruthy();
  expect(screen.getByText("Not confirmed yet")).toBeTruthy();
  expect(screen.getByText("The first 1 of 60 vendors.")).toBeTruthy();
});

test("a question back has its choices as buttons", async () => {
  talk(CLERK, question({ state: "asked_back", asked_back: "Which vendor do you mean?", choices: ["Udaharan Bearings", "Udaharan Traders"] }));
  reply("POST questions", 202, question({ id: "q-2", state: "waiting" }));
  await click("button", "Udaharan Traders");
  await waitFor(() => expect(requests("POST questions").length).toBe(1));
  expect(await body("POST questions")).toEqual({ question: "Udaharan Traders", conversation_id: "c-1" });
});

test("it can't decide, and opens the invoice instead", async () => {
  talk(MANAGER, question({ state: "cannot", cannot: "read_only", invoices: { rows: [row], total: null, filters: null } }));
  expect(await screen.findByText("I can't decide that for you.")).toBeTruthy();
  expect(screen.getByRole("link", { name: "K-1" }).getAttribute("href")).toBe("/documents/inv-1/result");
  for (const name of [/approve/i, /reject/i, /hold/i, /clear/i]) {
    expect(screen.queryByRole("button", { name })).toBeNull();
  }
});

// --- What Mizan has ready ---

const action = (changes: Partial<Schemas["ActionOut"]> = {}): Schemas["ActionOut"] => ({
  kind: "email", document_id: "inv-1", run_id: "run-1", number: "K-1", vendor: "Kalpanik", out_of_date: false, ...changes,
});

test("the draft starts only when its button is pressed", async () => {
  reply("GET inv-1", 200, document_({ id: "inv-1", doc_type: "invoice" }));
  for (let n = 0; n < 3; n++) reply("GET emails", 200, emails());
  talk(CLERK, question({ action: action() }));
  const button = await screen.findByRole("button", { name: "Draft an email" });
  const sent = () => ["POST emails", "POST confirm", "POST send", "POST investigation"].flatMap(requests);
  expect(sent()).toEqual([]);
  expect(screen.queryByRole("button", { name: "Send now" })).toBeNull(); // the preview comes first
  reply("POST emails", 202, {});
  await userEvent.click(button);
  await waitFor(() => expect(requests("POST emails").length).toBe(1));
  expect(requests("POST send").length).toBe(0);
});

test("without an address, the card opens the invoice at that place", async () => {
  reply("GET inv-1", 200, document_({ id: "inv-1", doc_type: "invoice" }));
  reply("GET result", 200, result());
  talk(MANAGER, question({ action: action() }));
  await click("button", "Add an address");
  expect(browser.url).toBe("/documents/inv-1/result#vendor-address");
});

test("an explanation starts only when its button is pressed", async () => {
  reply("GET inv-1", 200, document_({ id: "inv-1", doc_type: "invoice" }));
  talk(CLERK, question({ action: action({ kind: "explain" }) }));
  await screen.findByRole("button", { name: "Explain this result" });
  expect(requests("POST investigation")).toEqual([]);
});

test("a card about an older result isn't shown", async () => {
  talk(CLERK, question({ action: action({ out_of_date: true }) }));
  expect(await screen.findByText(/was checked again since/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Draft an email" })).toBeNull();
  expect(screen.getByRole("link", { name: "Invoice K-1" }).getAttribute("href")).toBe("/documents/inv-1/result");
});

// --- What can fail ---

test.each<[Question["error"], RegExp]>([
  ["ai_unavailable", /The AI didn't answer/],
  ["daily_questions_used", /Today's questions are used up/],
])("%s keeps what was found, with Retry", async (error, words) => {
  talk(CLERK, question({ state: "failed", error, invoices: { rows: [row], total: null, filters: null } }));
  expect(await screen.findByText(words)).toBeTruthy();
  expect(screen.getByRole("link", { name: "K-1" })).toBeTruthy();
  reply("POST retry", 202, question({ state: "waiting" }));
  await click("button", "Retry");
  await waitFor(() => expect(requests("POST retry").length).toBe(1));
});

test("a question that waits behind other work says so after ten seconds", async () => {
  const long = new Date(Date.now() - 11_000).toISOString();
  talk(CLERK, question({ state: "waiting", started_at: null, asked_at: long, steps: [] }));
  expect(await screen.findByText(/still busy with other work/)).toBeTruthy();
  expect(screen.getByText(/You can leave this page/)).toBeTruthy();
});

test("a search by words only says so", async () => {
  talk(CLERK, question({ keyword_only: true }));
  expect(await screen.findByText("Keyword search only")).toBeTruthy();
});

test("somebody else's conversation doesn't exist", async () => {
  reply("GET me", 200, CLERK);
  refuse("GET c-9", 404, "not_found", "There is no such question");
  open("/ask/c-9");
  expect(await screen.findByText("There is no such question")).toBeTruthy();
});

test("the invoice's page brings its number, and the person writes the question", async () => {
  reply("GET me", 200, CLERK);
  reply("GET inv-1", 200, document_({ id: "inv-1", doc_type: "invoice", document_number: "K-1", vendor_name: "Kalpanik" }));
  reply("GET result", 200, result());
  open("/documents/inv-1/result");
  await click("link", "Ask about this invoice");
  const box = await screen.findByLabelText("Your question");
  expect(box).toHaveProperty("value", "Invoice K-1 from Kalpanik: ");
  expect(requests("POST questions")).toEqual([]);
});
