/** The Policies page: the documents, one document, and the search. */
import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import type { Found, Policy } from "../policies";
import { ADMIN, browser, CLERK, MANAGER, open, refuse, reply, requests } from "../testing";

const VENDOR = { id: "v-4", name: "Udaharan Bearings" };
const policy = (changes: Partial<Policy> = {}): Policy => ({
  id: "p-2",
  title: "Matching Policy",
  version: 2,
  valid_from: "2026-04-01",
  valid_to: null,
  state: "valid",
  vendor: null,
  section_count: 1,
  found_by_meaning: true,
  ...changes,
});
const POLICIES = [
  policy(),
  policy({ id: "p-1", version: 1, valid_from: "2025-04-01", valid_to: "2026-03-31", state: "old" }),
  policy({ id: "p-3", title: "Supply Agreement", version: 1, vendor: VENDOR }),
];
const found = (changes: Partial<Found> = {}): Found => ({
  policy_id: "p-2",
  title: "Matching Policy",
  version: 2,
  vendor: null,
  page: 2,
  heading: "7. Extra charges",
  text: "Freight needs review.\nAlways.",
  found_by: "both",
  ...changes,
});

function show(user = CLERK, items = POLICIES) {
  reply("GET me", 200, user);
  reply("GET policies", 200, { items });
  open("/policies");
}
const text = () => document.body.textContent;

async function ask(question = "Who pays freight?") {
  await userEvent.type(await screen.findByLabelText(/^Question/), question);
  await userEvent.click(screen.getByRole("button", { name: "Search" }));
}
const answer = (sections: Found[], keyword_only = false, checked_on = "2026-12-29") =>
  reply("POST search", 200, { sections, keyword_only, checked_on });

test.each([CLERK, MANAGER, ADMIN])("the $role sees the documents, valid and old", async (user) => {
  show(user);
  const table = await screen.findByRole("region", { name: "Policies" });
  const [, now, old, agreement] = within(table).getAllByRole("row").map((row) => row.textContent);
  expect(now).toBe("Matching Policy2From 1 Apr 2026ValidEvery vendor");
  expect(old).toBe("Matching Policy11 Apr 2025 to 31 Mar 2026OldEvery vendor");
  expect(agreement).toContain("Udaharan Bearings");
  expect(screen.getByRole("link", { name: "Policies" })).toBeTruthy();
});

test("no policies yet", async () => {
  show(CLERK, []);
  await screen.findByText("No policies have been loaded yet.");
  expect(screen.queryByRole("button", { name: "Search" })).toBeNull();
});

test("a result shows where it stands, its exact text and how it was found", async () => {
  show();
  answer([
    found(),
    found({ heading: "2. Price", found_by: "words", vendor: VENDOR }),
    found({ heading: "3. Tax", found_by: "meaning" }),
  ]);
  await ask();
  await screen.findByText(/Sections found: 3 for “Who pays freight\?”, as valid on 29 Dec 2026/);
  const [first, second, third] = screen.getAllByRole("listitem").map((item) => item.textContent);
  expect(first).toBe(
    "7. Extra chargesFound by bothMatching Policy, version 2, page 2Freight needs review.\nAlways.",
  );
  expect(second).toContain("Found by words");
  expect(second).toContain("only for Udaharan Bearings");
  expect(third).toContain("Found by meaning");
  expect(await requests("POST search")[0]?.json()).toEqual({ question: "Who pays freight?" });
});

test("the vendor and the date go along", async () => {
  show();
  answer([found()], false, "2026-03-15");
  await userEvent.selectOptions(await screen.findByLabelText(/^Vendor/), "Udaharan Bearings");
  fireEvent.change(screen.getByLabelText(/^Checked on/), { target: { value: "2026-03-15" } });
  await ask();
  await screen.findByText(/as valid on 15 Mar 2026, for Udaharan Bearings/);
  expect(await requests("POST search")[0]?.json()).toEqual({
    question: "Who pays freight?",
    vendor_id: "v-4",
    checked_on: "2026-03-15",
  });
});

test("nothing suitable found", async () => {
  show();
  answer([]);
  await ask();
  await screen.findByText(/Nothing suitable found/);
  expect(text()).not.toContain("Keyword search only");
});

test("keyword search only", async () => {
  show();
  answer([found({ found_by: "words" })], true);
  await ask();
  await screen.findByText("Keyword search only");
  expect(text()).toContain("Found by words");
});

test("a failed search says so, and an empty question isn't sent", async () => {
  show();
  await ask("   ");
  expect(requests("POST search")).toHaveLength(0);
  refuse("POST search", 500, "internal_error", "Something broke");
  await ask();
  expect((await screen.findByRole("alert")).textContent).toContain("Something broke");
});

test("the text of a document is shown as text, never as HTML", async () => {
  const html = '<img src=x onerror="alert(1)"><b>bold</b>';
  show();
  answer([found({ text: html, heading: html, title: html })]);
  await ask();
  await screen.findByText(/Sections found/);
  expect(screen.getAllByText(html)).toHaveLength(3);
  expect(document.querySelector("img, main b")).toBeNull();
});

test("one document, with all its sections", async () => {
  show();
  reply("GET p-1", 200, {
    ...POLICIES[1],
    found_by_meaning: false,
    sections: [
      { page: 1, heading: "1. Purpose", text: "Why <b>this</b> exists." },
      { page: 2, heading: "2. Freight", text: "One.\nTwo." },
    ],
  });
  await userEvent.click((await screen.findAllByRole("link", { name: "Matching Policy" }))[1]!);
  await screen.findByRole("heading", { name: "2. Freight" });
  expect(browser.url).toBe("/policies/p-1");
  expect(text()).toContain("OldVersion 1. 1 Apr 2025 to 31 Mar 2026. For every vendor.");
  expect(text()).toContain("Why <b>this</b> exists.Page 1");
  expect(text()).toContain("searches are by keyword only");
});

test("a policy that isn't there", async () => {
  reply("GET me", 200, CLERK);
  refuse("GET nope", 404, "not_found", "Not found");
  open("/policies/nope");
  expect((await screen.findByRole("alert")).textContent).toContain("Not found");
});

test("a link to a section goes to that section", async () => {
  const seen: string[] = [];
  Element.prototype.scrollIntoView = function () {
    seen.push(this.id);
  };
  reply("GET me", 200, CLERK);
  reply("GET p-1", 200, {
    ...policy(),
    sections: [
      { heading: "4. Price", page: 1, text: "Both limits." },
      { heading: "5. Quantity", page: 2, text: "Accepted only." },
    ],
  });
  open("/policies/p-1#section-5");
  await screen.findByRole("heading", { name: "5. Quantity" });
  expect(seen).toEqual(["section-5"]);
});
