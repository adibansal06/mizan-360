/** The email to the vendor: the draft, the last look, and what became of it. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { contact, document_, email, emails, linked, result, vendor } from "../fixtures";
import { ADMIN, CLERK, MANAGER, open, refuse, reply, requests } from "../testing";
import { ASK_FIRST, EMAIL_ERROR } from "../words";

function show(answer: unknown, me: unknown = MANAGER, found = result()) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, found);
  reply("GET emails", 200, answer);
  open("/documents/inv-1/result");
}
const withEmail = (changes: Parameters<typeof email>[0] = {}) => emails({ emails: [email(changes)] });
const card = async () =>
  within((await screen.findByRole("heading", { name: "Vendor email" })).closest("section")!);
const press = async (name: string | RegExp) =>
  userEvent.click(await screen.findByRole("button", { name }));
const body = async (call: string) => (await requests(call)[0]!.json()) as unknown;
const button = (name: string) => screen.getByRole<HTMLButtonElement>("button", { name });

test("it says why an email helps, and drafts it with the proposed request", async () => {
  show(emails());
  const before = await card();
  expect(await before.findByText(/nothing goes out before you have read and confirmed it/)).toBeTruthy();
  expect(before.getByText("Has the warehouse confirmed its count?")).toBeTruthy();
  reply("POST emails", 202, email({ state: "writing", text: null, preview: null }));
  reply("GET emails", 200, withEmail({ state: "writing", text: null, preview: null }));
  reply("GET emails", 200, withEmail());
  await press("Draft an email");
  expect((await screen.findByText(/Mizan is drafting the email/)).getAttribute("role")).toBe("status");
  expect(await body("POST emails")).toEqual({
    run_id: "run-1", request: "corrected_invoice", contact_id: "c-1",
  });
  expect(await screen.findByLabelText("Subject")).toBeTruthy(); // asked again by itself
});

test("if our own team comes first, it says whom to ask, and offers no draft", async () => {
  show(emails({ about: null, proposed_request: null, ask_first: ["find_receipt"], before: [] }));
  expect(await (await card()).findByText(ASK_FIRST.find_receipt)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Draft an email" })).toBeNull();
});

test("an invoice that needs no email has no card", async () => {
  show(emails({ about: null, proposed_request: null, before: [] }));
  await screen.findByRole("heading", { name: "The reasons" });
  await waitFor(() => expect(screen.queryByRole("heading", { name: "Vendor email" })).toBeNull());
});

test("the draft is edited beside the facts, then shown exactly as it goes out", async () => {
  const user = userEvent.setup();
  show(withEmail());
  const facts = within(await screen.findByRole("region", { name: "The facts of the case" }));
  expect(facts.getByText("Line 1, Ball bearing 6204")).toBeTruthy();
  expect(facts.getByText("Quantity on this invoice").nextSibling?.textContent).toBe("120");
  expect(screen.getByText(/Drafted with AI/)).toBeTruthy();
  const text = screen.getByLabelText("Text");
  await user.clear(text);
  await user.type(text, "Please help.");
  const changed = email({ version: 3, text: "Please help." });
  changed.preview!.body = "Dear team,\n\nPlease help.\n";
  reply("PATCH e-1", 200, changed);
  reply("GET emails", 200, emails({ emails: [changed] }));
  await press("Check the email");
  const title = await screen.findByRole("heading", { name: `Send this email to ${contact.email}?` });
  expect(document.activeElement).toBe(title);
  expect(screen.getByText(/Please help\./)).toBeTruthy();
  expect(await body("PATCH e-1")).toEqual({
    version: 2, contact_id: "c-1", subject: email().subject, text: "Please help.",
  });
  expect(requests("POST confirm")).toHaveLength(0);
});

test("one click confirms exactly this email, and then sends it", async () => {
  show(withEmail());
  await press("Check the email");
  expect(requests("PATCH e-1")).toHaveLength(0); // nothing was changed
  reply("POST confirm", 200, email({ state: "confirmed" }));
  reply("POST send", 202, email({ state: "queued" }));
  reply("GET emails", 200, withEmail({ state: "queued" }));
  const sent = { state: "sent", sent_at: "2026-12-29T10:05:00Z", sent_by: "Ravi Manager" } as const;
  reply("GET emails", 200, withEmail(sent));
  await userEvent.dblClick(await screen.findByRole("button", { name: "Send now" }));
  const sha256 = "a".repeat(64);
  await screen.findByText(`Sent to ${contact.email}`);
  expect(await body("POST confirm")).toEqual({ version: 2, sha256, numbers_seen: false });
  expect(await body("POST send")).toEqual({ sha256, send_another: false });
  expect(requests("POST send")).toHaveLength(1);
  expect(screen.getByText(/by Ravi Manager\. Reference: MZ-7F3K2/)).toBeTruthy();
  await waitFor(() => expect(requests("GET result").length).toBeGreaterThan(1)); // waiting since
});

test("numbers that aren't in the case are named, and must be ticked", async () => {
  show(withEmail({ numbers_not_in_case: ["77"] }));
  await press("Check the email");
  expect(await screen.findByText(/These aren't in the case: 77/)).toBeTruthy();
  expect(button("Send now").disabled).toBe(true);
  await userEvent.click(screen.getByLabelText("I have checked them"));
  expect(button("Send now").disabled).toBe(false);
});

test("a second email about the same invoice is asked for", async () => {
  show(withEmail({ sent_before: true }));
  await press("Check the email");
  expect(button("Send now").disabled).toBe(true);
  await userEvent.click(screen.getByLabelText("Send another one"));
  expect(button("Send now").disabled).toBe(false);
});

test("an email about an older result counts too: it is said before the draft", async () => {
  const old = { run_id: "run-0", state: "sent", sent_at: "2026-12-29T10:05:00Z" } as const;
  show(withEmail(old));
  expect(await screen.findByRole("button", { name: "Draft another email" })).toBeTruthy();
});

test("an earlier unknown email is settled before another one can go", async () => {
  const old = email({ id: "e-0", run_id: "run-0", state: "unknown", error: "no_answer" });
  show(emails({ emails: [old] }));
  expect(await screen.findByText(/no other one can go out/)).toBeTruthy(); // before the draft
  expect(button("It was sent")).toBeTruthy();
  reply("POST emails", 202, email({ settle_first: true }));
  reply("GET emails", 200, emails({ emails: [email({ settle_first: true }), old] }));
  await press("Draft an email");
  await press("Check the email");
  expect(screen.getByText(/First say whether the earlier email/)).toBeTruthy();
  expect(button("Send now").disabled).toBe(true);
});

test("a decided invoice that has changed since: no draft, and no sending", async () => {
  const cannot_write = "decided_and_changed" as const;
  show(emails({ cannot_write }));
  expect(await screen.findByText(EMAIL_ERROR[cannot_write])).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Draft an email" })).toBeNull();
});

test("the same with a draft that was there already", async () => {
  const cannot = "decided_and_changed" as const;
  show(emails({ cannot_write: cannot, emails: [email({ cannot_send: cannot })] }));
  expect(await screen.findByText(EMAIL_ERROR[cannot])).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Check the email" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Send now" })).toBeNull();
});

test("what stops it is said before the click, and a refusal after it", async () => {
  show(withEmail({ state: "confirmed", cannot_send: "address_not_allowed" }));
  expect(await screen.findByText(EMAIL_ERROR.address_not_allowed)).toBeTruthy();
  expect(button("Send now").disabled).toBe(true);
});

test("a refusal by the server is shown, and the page loads how it is now", async () => {
  show(withEmail({ state: "confirmed" }));
  refuse("POST send", 409, "out_of_date", "This result is out of date");
  reply("GET emails", 200, withEmail({ state: "confirmed", cannot_send: "out_of_date" }));
  await press("Send now");
  expect((await screen.findByRole("alert")).textContent).toContain("This result is out of date");
  expect(requests("POST confirm")).toHaveLength(0); // it was confirmed already
});

test("another request is written again only after a click", async () => {
  show(withEmail());
  await userEvent.selectOptions(await screen.findByLabelText("Request"), "credit_note");
  expect(button("Check the email").disabled).toBe(true);
  reply("PATCH e-1", 200, email({ state: "writing" }));
  reply("GET emails", 200, withEmail({ state: "writing" }));
  await press("Write the text again");
  await screen.findByText(/Mizan is drafting the email/);
  expect(await body("PATCH e-1")).toEqual({ version: 2, request: "credit_note" });
});

test("the standard template says so, and why", async () => {
  show(withEmail({ written_by: "template", template_because: "ai_unavailable" }));
  expect(await screen.findByText("Standard template used, because the AI service didn't answer.")).toBeTruthy();
});

test("a failed email says why, and a person may send it again", async () => {
  show(withEmail({ state: "failed", error: "no_connection" }));
  expect(await screen.findByText("The email wasn't sent")).toBeTruthy();
  expect(screen.getByText(EMAIL_ERROR.no_connection)).toBeTruthy();
  expect(button("Send again").disabled).toBe(false);
});

test.each([["It was sent", true], ["It wasn't sent", false]])(
  "an unknown one is settled by a person, never sent again: %s", async (name, was_sent) => {
    show(withEmail({ state: "unknown", error: "no_answer" }));
    expect(await screen.findByText("We don't know whether this email was sent")).toBeTruthy();
    expect(screen.getByText("MZ-7F3K2").tagName).toBe("STRONG");
    expect(screen.queryByRole("button", { name: /Send/ })).toBeNull();
    reply("POST settle", 200, email());
    await press(name);
    await waitFor(() => expect(requests("POST settle")).toHaveLength(1));
    expect(await body("POST settle")).toEqual({ version: 2, was_sent });
  },
);

test("an unknown one about an older result can still be settled", async () => {
  show(withEmail({ state: "unknown", error: "no_answer", run_id: "run-0" }));
  expect(await screen.findByRole("button", { name: "It was sent" })).toBeTruthy();
  expect(button("Draft an email")).toBeTruthy();
});

test("an admin reads, and changes nothing", async () => {
  show(withEmail(), ADMIN);
  expect(await screen.findByText("This email hasn't been sent.")).toBeTruthy();
  expect((await card()).queryByRole("button")).toBeNull();
});

test("the result says since when the supplier is asked", async () => {
  const found = result();
  found.case!.waiting_for_supplier_since = "2026-12-29T10:05:00Z";
  show(emails(), CLERK, found);
  expect(await screen.findByText(/Waiting for the supplier since 29 Dec 2026/)).toBeTruthy();
});

// ---- The vendor's addresses ----

const saved = { ...contact, added_by: "Ravi Manager", added_at: "2026-12-29T09:00:00Z" };

test("a Finance Manager adds an address and removes it", async () => {
  show(emails({ recipients: [] }));
  const input = await screen.findByLabelText("Add an address");
  expect(screen.getByText(/never from this invoice/)).toBeTruthy();
  reply("POST contacts", 201, { items: [saved] });
  reply("GET contacts", 200, { items: [saved] });
  await userEvent.type(input, `${contact.email}{Enter}`);
  expect(await screen.findByText(contact.email)).toBeTruthy();
  expect(await body("POST contacts")).toEqual({ email: contact.email });
  reply("DELETE c-1", 200, { items: [] });
  await press(`Remove ${contact.email}`);
  await waitFor(() => expect(screen.queryByText(contact.email)).toBeNull());
  expect(requests("DELETE c-1")).toHaveLength(1);
});

test("a clerk only sees them", async () => {
  reply("GET contacts", 200, { items: [saved] });
  show(emails(), CLERK);
  expect(await screen.findByText(contact.email)).toBeTruthy();
  expect(screen.queryByLabelText("Add an address")).toBeNull();
  expect(screen.queryByRole("button", { name: /^Remove/ })).toBeNull();
});

test("an unconfirmed vendor has no addresses", async () => {
  reply("GET vendor", 200, linked({ status: "not_confirmed", vendor: vendor({ status: "unverified" }) }));
  show(emails());
  await screen.findByText("Not confirmed");
  expect(screen.queryByText("Email addresses")).toBeNull();
});
