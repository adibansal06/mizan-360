/** Settings: the password and the theme. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { CLERK, open, refuse, reply, requests } from "../testing";

function show(me: object = {}) {
  reply("GET me", 200, { ...CLERK, ...me });
  open("/settings");
}
const field = (name: string) => screen.findByLabelText<HTMLInputElement>(name);
async function fill(now: string, next: string, again = next) {
  await userEvent.type(await field("Password now"), now);
  await userEvent.type(await field("New password"), next);
  await userEvent.type(await field("New password again"), again);
  await userEvent.click(screen.getByRole("button", { name: "Change password" }));
}

test("the password is sent exactly as typed, and the person stays logged in", async () => {
  show();
  reply("POST password", 200, CLERK);
  await fill("the old one", " a short sentence ");
  await screen.findByText("Your password is changed. Every other device is logged out.");
  expect(await requests("POST password")[0]!.json()).toEqual({
    current_password: "the old one", new_password: " a short sentence ",
  });
  expect((await field("Password now")).value).toBe("");
  expect(requests("GET me")).toHaveLength(1);
});

test("password managers can tell the fields apart, and the passwords can be shown", async () => {
  show();
  expect((await field("Password now")).autocomplete).toBe("current-password");
  expect((await field("New password again")).autocomplete).toBe("new-password");
  expect(document.querySelector<HTMLInputElement>("[autocomplete=username]")!.value).toBe("clerk");
  await userEvent.click(screen.getByLabelText("Show the passwords"));
  expect((await field("Password now")).type).toBe("text");
});

test("what is wrong is said before anything is sent", async () => {
  show();
  await fill("the old one", "too short");
  await screen.findByText("The new password needs at least 12 characters.");
  await fill("x", "xxxxxxxxxxx", "different");
  await screen.findByText("The two new passwords aren't the same.");
  expect(requests("POST password")).toHaveLength(0);
});

test("a wrong present password is said, and logs nobody out", async () => {
  show();
  refuse("POST password", 403, "wrong_password", "The present password isn't right");
  await fill("a guess", "a short sentence");
  await screen.findByText(/The present password isn't right/);
  expect(screen.getByRole("heading", { name: "Settings" })).toBeTruthy();
});

test("the shared accounts of the demo can't change it", async () => {
  show({ can_change_password: false });
  await screen.findByText("These demo accounts are shared, so their password can't be changed here.");
  expect(screen.queryByLabelText("Password now")).toBeNull();
});

test("the theme is chosen here, or left to the device", async () => {
  show();
  await userEvent.click(await screen.findByRole("button", { name: "Dark" }));
  expect(document.documentElement.dataset.theme).toBe("dark");
  expect(within(screen.getByRole("button", { name: "Dark" })).getByText("In use")).toBeTruthy();
  const follow = screen.getByLabelText<HTMLInputElement>("Follow this device's own setting");
  expect(follow.checked).toBe(false);
  await userEvent.click(follow);
  expect(document.documentElement.dataset.theme).toBe("light"); // the test's device
  expect(follow.checked).toBe(true);
});
