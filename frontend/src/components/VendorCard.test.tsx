/** The vendor of a document: what is shown, and who can link or confirm it. */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { document_, linked, reason, result, run, vendor } from "../fixtures";
import { ADMIN, CLERK, hold, MANAGER, open, refuse, reply, requests } from "../testing";

const NEW_GSTIN = "03ZQDCU0000D1ZX";
const TO_CONFIRM = {
  vendor_id: "v-1", name: "Udaharan Bearings Pvt. Ltd.", gstins: ["06ZQDCU0000D1ZN"],
  gstins_on_no_document: [], pan: "ZQDCU0000D",
};
const unconfirmed = linked({
  status: "not_confirmed",
  vendor: vendor({ status: "unverified", confirmed_by: null, confirmed_at: null }),
  to_confirm: TO_CONFIRM,
});
const newRegistration = linked({
  status: "suggested", vendor: null, linked_via: null, linked_at: null, printed_gstin: NEW_GSTIN,
  usable_gstin: NEW_GSTIN, gstin_to_add: NEW_GSTIN, suggestions: [{ vendor: vendor(), because: "same_pan" }], can_link: true,
});
const noGstin = linked({
  status: "suggested", vendor: null, linked_via: null, linked_at: null, printed_name: "Udaharan Bearing",
  printed_gstin: null, usable_gstin: null, gstin_on_page: false, gstin_to_add: null, can_link: true,
  suggestions: [{ vendor: vendor(), because: "similar_name" }],
});

function show(answer: unknown, me = MANAGER) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result());
  reply("GET vendor", 200, answer);
  open("/documents/inv-1/result");
}
async function card() {
  const section = (await screen.findByRole("heading", { name: "Vendor" })).closest("section")!;
  await waitFor(() => expect(within(section).queryByText("Loading…")).toBeNull());
  return within(section);
}
const button = (name: string | RegExp) => screen.queryByRole("button", { name });
const saved = (answer: unknown, call: string) => {
  reply(call, 200, answer);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result());
  reply("GET vendor", 200, answer);
};

test("a confirmed vendor is shown, with nothing to do", async () => {
  show(linked());
  const vendorCard = await card();
  expect(vendorCard.getByText("Confirmed")).toBeTruthy();
  expect(vendorCard.getByText(/Linked by its GSTIN/)).toBeTruthy();
  const titles = screen.getAllByRole("heading", { level: 2 }).map((title) => title.textContent);
  expect(titles.indexOf("Vendor")).toBeLessThan(titles.indexOf("Decision")); // settle it first
  // Only its addresses can still be changed.
  expect(vendorCard.getAllByRole("button").map(({ textContent }) => textContent)).toEqual(["Add"]);
  expect(vendorCard.getAllByRole("textbox")).toEqual([vendorCard.getByLabelText("Add an address")]);
});

test("a Finance Manager sees exactly what is accepted, and sends exactly that", async () => {
  show(unconfirmed);
  const vendorCard = await card();
  expect(vendorCard.getByText("Not confirmed")).toBeTruthy();
  const accepted = within(vendorCard.getByRole("group", { name: "You accept exactly this" }));
  for (const value of [TO_CONFIRM.name, TO_CONFIRM.gstins[0]!, TO_CONFIRM.pan]) {
    expect(accepted.getByText(value)).toBeTruthy();
  }
  await userEvent.type(vendorCard.getByLabelText("Reason (optional)"), " Called them ");
  saved(linked(), "POST confirm");
  await userEvent.click(button("Confirm this vendor")!);
  await screen.findByText("Confirmed");
  expect(await requests("POST confirm")[0]!.json()).toEqual({
    accepted: TO_CONFIRM, reason: "Called them",
  });
});

test.each([["an AP Executive", CLERK], ["an admin", ADMIN]])("%s can't confirm", async (_, me) => {
  show(unconfirmed, me);
  await screen.findByText("A Finance Manager must confirm this new vendor.");
  expect(button("Confirm this vendor")).toBeNull();
});

test("a new GST registration is compared, and linking it says that the GSTIN is added", async () => {
  show(newRegistration);
  const vendorCard = await card();
  expect(vendorCard.getByText("Suggested")).toBeTruthy();
  expect(vendorCard.getByText(/Same company, new GST registration/)).toBeTruthy();
  expect(vendorCard.getByText("Udaharan Bearings")).toBeTruthy(); // printed
  expect(vendorCard.getByText("Udaharan Bearings Pvt. Ltd.")).toBeTruthy(); // suggested
  expect(vendorCard.getByText(new RegExp(`adds the GSTIN ${NEW_GSTIN}`))).toBeTruthy();
  expect(vendorCard.queryByLabelText(/Find another vendor/)).toBeNull(); // another PAN is refused
  saved(linked(), "POST link");
  await userEvent.click(button("Link to this vendor")!);
  await screen.findByText("Confirmed");
  expect(await requests("POST link")[0]!.json()).toEqual({
    vendor_id: "v-1", current_vendor_id: null, add_gstin: NEW_GSTIN, reason: null,
  });
});

test("an AP Executive can't add a GSTIN, but can link a document without one", async () => {
  show(newRegistration, CLERK);
  await screen.findByText("A Finance Manager must add this GSTIN to the vendor.");
  expect(button("Link to this vendor")).toBeNull();
});

test("a GSTIN that isn't on the page is never said to be added, so an AP Executive can link", async () => {
  show({ ...newRegistration, gstin_on_page: false, gstin_to_add: null }, CLERK);
  await screen.findByText(/wasn't found on the page, so it isn't added to the vendor/);
  expect(screen.queryByText(/adds the GSTIN/)).toBeNull();
  expect(screen.queryByLabelText(/Find another vendor/)).toBeNull(); // another PAN is refused
  saved(linked(), "POST link");
  await userEvent.click(button("Link to this vendor")!);
  await waitFor(() => expect(requests("POST link")).toHaveLength(1));
  expect(await requests("POST link")[0]!.json()).toMatchObject({ add_gstin: null });
});

test("a GSTIN that is on no document is named before the vendor is confirmed", async () => {
  const to_confirm = { ...TO_CONFIRM, gstins: [NEW_GSTIN, ...TO_CONFIRM.gstins], gstins_on_no_document: [NEW_GSTIN] };
  show({ ...unconfirmed, to_confirm });
  const vendorCard = await card();
  expect(vendorCard.getByText(new RegExp(`No document shows ${NEW_GSTIN} now`))).toBeTruthy();
  saved(linked(), "POST confirm");
  await userEvent.click(button("Confirm this vendor")!);
  await screen.findByText("Confirmed");
  expect(await requests("POST confirm")[0]!.json()).toMatchObject({ accepted: to_confirm });
});

test("a known company with a similar name is a warning, and doesn't block", async () => {
  const known = vendor({ id: "v-2", name: "Udaharan Bearings LLP", gstins: ["03ZQZCK0000Z1Z8"] });
  show({ ...unconfirmed, look_alikes: [known] });
  const vendorCard = await card();
  const warning = vendorCard.getByText(/different company with a similar name/).parentElement!;
  for (const words of [TO_CONFIRM.name, TO_CONFIRM.gstins[0]!, known.name!, known.gstins[0]!]) {
    expect(warning.textContent).toContain(words);
  }
  expect((button("Confirm this vendor") as HTMLButtonElement).disabled).toBe(false);
});

test("a similar name is only a hint, and any confirmed vendor can be found", async () => {
  show(noGstin, CLERK);
  await screen.findByText(/Similar name. A name proves nothing/);
  expect(button("Link to this vendor")).toBeTruthy();
  reply("GET vendors", 200, { items: [vendor({ id: "v-2", name: "Kahani Safety Products LLP" })] });
  await userEvent.type(screen.getByLabelText("Find another vendor"), "kahani");
  await userEvent.click(button("Find")!);
  const found = (await screen.findByText("Kahani Safety Products LLP")).closest("li")!;
  expect(new URL(requests("GET vendors")[0]!.url).searchParams.get("q")).toBe("kahani");
  saved(linked({ linked_via: "person", linked_by: "Asha Clerk" }), "POST link");
  await userEvent.click(within(found).getByRole("button", { name: "Link to this vendor" }));
  await screen.findByText(/Linked by Asha Clerk/);
  expect(await requests("POST link")[0]!.json()).toMatchObject({ vendor_id: "v-2", add_gstin: null });
});

test("a person's own choice can be changed", async () => {
  show(linked({ linked_via: "person", linked_by: "Asha Clerk", usable_gstin: null, gstin_to_add: null, can_link: true }), CLERK);
  await screen.findByText(/Linked by Asha Clerk/);
  expect(screen.queryByLabelText(/Find another vendor/)).toBeNull();
  await userEvent.click(button("Change the vendor")!);
  reply("GET vendors", 200, { items: [vendor(), vendor({ id: "v-2", name: "Kahani" })] });
  await userEvent.click(button("Find")!);
  await screen.findByText("Kahani");
  expect(screen.getAllByRole("button", { name: "Link to this vendor" })).toHaveLength(1); // not itself
  saved(linked(), "POST link");
  await userEvent.click(button("Link to this vendor")!);
  await waitFor(() => expect(requests("POST link")).toHaveLength(1));
  expect(await requests("POST link")[0]!.json()).toMatchObject({ current_vendor_id: "v-1" });
});

test("G2: 409 shows the new state, and nothing is sent again", async () => {
  show(unconfirmed);
  await screen.findByText("Not confirmed");
  refuse("POST confirm", 409, "vendor_changed", "The vendor changed. Look at it again");
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result());
  reply("GET vendor", 200, linked());
  await userEvent.click(button("Confirm this vendor")!);
  await screen.findByText(/changed while you were looking at it. Nothing was saved/);
  await screen.findByText("Confirmed");
  expect(button("Confirm this vendor")).toBeNull();
  expect(requests("POST confirm")).toHaveLength(1);
});

test("fast clicks confirm once", async () => {
  show(unconfirmed);
  await screen.findByText("Not confirmed");
  const send = hold("POST confirm");
  act(() => {
    for (let n = 0; n < 3; n++) button("Confirm this vendor")!.click();
  });
  await send(200, linked());
  expect(requests("POST confirm")).toHaveLength(1);
});

test("an order shows its vendor on its own page", async () => {
  reply("GET me", 200, MANAGER);
  reply("GET po-1", 200, document_({ id: "po-1", doc_type: "purchase_order" }));
  open("/documents/po-1");
  expect((await card()).getByText("Confirmed")).toBeTruthy();
});

test("the missing checks come last and in a quieter style than the real problem", async () => {
  const missing = reason("Mizan can't check everything yet: totals.", {
    outcome: "NEEDS_REVIEW", rule: null, code: "checks_not_built", line: null,
  });
  reply("GET me", 200, MANAGER);
  reply("GET inv-1", 200, document_());
  const problem = reason("Line 1: 120 invoiced.");
  reply("GET result", 200, result({ run: run({ reasons: [missing, problem] }) }));
  open("/documents/inv-1/result");
  const quiet = await screen.findByText(/can't check everything yet/);
  expect(quiet.closest("li")).toBeNull();
  expect(quiet.className).toContain("text-note");
  const order = screen.getByText("Line 1: 120 invoiced.").compareDocumentPosition(quiet);
  expect(order & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
