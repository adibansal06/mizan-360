/** Settings: the matching limits. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { wrongWith } from "../limits";
import { ADMIN, CLERK, MANAGER, open, refuse, reply, requests } from "../testing";

const LIMITS = {
  price_pct: "1", price_abs: "50.00", line_abs: "1.00", total_abs: "1.00",
  qty_tol: "0", dup_amount_pct: "1", dup_days: "7",
};
const inForce = (more = {}) => ({
  version: 1, limits: LIMITS, changed_by: null, since: "2020-12-27T06:00:00Z", reason: null,
  open_invoices: 35, ...more,
});
function show(more = {}, me: object = MANAGER) {
  reply("GET me", 200, me);
  reply("GET limits", 200, inForce(more));
  open("/settings/limits");
}
const field = (name: string) => screen.findByLabelText<HTMLInputElement>(name);
async function type(name: string, value: string) {
  await userEvent.clear(await field(name));
  await userEvent.type(await field(name), value);
}
const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));

test("old and new values and the number of invoices are shown before saving", async () => {
  show();
  await screen.findByText(/Version 1, the standard limits, in force since 27 Dec 2020/);
  await type("Difference in rupees", "75.5");
  await userEvent.type(await field("Why do you change this?"), " Agreed with audit ");
  await click("Review the change");
  await screen.findByText(/the 35 open invoices are checked again/);
  const item = screen.getByText("Price, difference for each unit").closest("li")!;
  expect(item.textContent).toContain("₹50.00 becomes ₹75.50");
  expect(within(item.parentElement!).getAllByRole("listitem")).toHaveLength(1);
  expect(requests("POST limits")).toHaveLength(0);

  const limits = { ...LIMITS, price_abs: "75.50" };
  const saved = inForce({ version: 2, limits, changed_by: "Ravi Manager", reason: "Agreed with audit" });
  reply("POST limits", 201, { ...saved, checked_again: 35 });
  reply("GET limits", 200, saved);
  await click("Save the new limits");
  await screen.findByText("Version 2 is in force. 35 open invoices are being checked again.");
  await screen.findByText(/changed by Ravi Manager/);
  expect(await requests("POST limits")[0]!.json()).toEqual({
    version: 1, limits: { ...LIMITS, price_abs: "75.5" }, reason: "Agreed with audit",
    quantity_confirmed: false,
  });
  await screen.findByRole("heading", { name: "Save as version 3" });
});

test("a quantity above 0 needs a second confirmation", async () => {
  show();
  await type("Billed above accepted", "2");
  await userEvent.type(await field("Why do you change this?"), "Rolls vary");
  await click("Review the change");
  const save = await screen.findByRole<HTMLButtonElement>("button", { name: "Save the new limits" });
  expect(save.disabled).toBe(true);
  await userEvent.click(screen.getByLabelText(/Yes, vendors may bill up to 2 units more/));
  expect(save.disabled).toBe(false);
});

test("a reason, a change and right values are needed", async () => {
  show();
  await field("Difference in percent");
  await click("Review the change");
  await screen.findByText("Nothing has changed yet.");
  await type("Difference in percent", "10.5");
  await screen.findByText("Use at most 10.");
  await screen.findByText("Look at the marked fields first.");
  await type("Difference in percent", "2");
  await screen.findByText("Write a reason first.");
});

test("who comes second is told, and sees the limits in force now", async () => {
  show();
  await type("Dates within", "14");
  await userEvent.type(await field("Why do you change this?"), "x");
  await click("Review the change");
  refuse("POST limits", 409, "limits_changed", "Somebody has changed the limits");
  reply("GET limits", 200, inForce({ version: 2, limits: { ...LIMITS, dup_days: "30" }, changed_by: "Nila Admin" }));
  await click("Save the new limits");
  await screen.findByText(/Nothing of yours was saved/);
  await screen.findByRole("heading", { name: "Save as version 3" });
  expect((await field("Dates within")).value).toBe("30");
});

test.each([
  ["price_pct", "10", true], ["price_pct", "10.00", true], ["price_pct", "10.01", false],
  ["price_pct", "", false], ["price_pct", "-1", false], ["price_abs", "1.005", false],
  ["price_abs", "123456789.50", true], ["dup_days", "365", true], ["dup_days", "366", false],
  ["dup_days", "1.5", false], ["qty_tol", "0.125", true], ["line_abs", "1e1", false],
] as const)("%s %s", (name, value, isRight) => {
  expect(wrongWith(name, value) === null).toBe(isRight);
});

test("the tab is for a Finance Manager and an Admin", async () => {
  show({}, ADMIN);
  await userEvent.click(await screen.findByRole("link", { name: "Your account" }));
  await screen.findByLabelText("Password now");
  screen.getByRole("link", { name: "Matching limits" });
});

test("an AP Executive has no such tab", async () => {
  reply("GET me", 200, CLERK);
  open("/settings");
  await screen.findByLabelText("Password now");
  expect(screen.queryByRole("link", { name: "Matching limits" })).toBeNull();
});
