/** The menu, the theme and the title in the browser's tab. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import html from "../index.html?raw";
import { ADMIN, browser, CLERK, MANAGER, open, reply, sessionEnded } from "./testing";

const root = document.documentElement;
let isDark: boolean;
let tellDevice: (() => void) | undefined;

/** What index.html does before anything is drawn. */
function startPage() {
  const script = /<script>([\s\S]*?)<\/script>/.exec(html)![1]!;
  // eslint-disable-next-line @typescript-eslint/no-implied-eval, @typescript-eslint/no-unsafe-call
  new Function(script)();
}

beforeEach(() => {
  isDark = false;
  tellDevice = undefined;
  localStorage.clear();
  vi.stubGlobal("matchMedia", () => ({
    get matches() {
      return isDark;
    },
    addEventListener: (_: string, listener: () => void) => (tellDevice = listener),
    removeEventListener: () => undefined,
  }));
  startPage();
});
afterEach(() => {
  delete root.dataset.theme;
  delete root.dataset.menu;
});

const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));

test("until somebody chooses, the theme is the device's, also when that changes", async () => {
  isDark = true;
  startPage();
  expect(root.dataset.theme).toBe("dark");
  sessionEnded("GET me");
  open();
  await screen.findByRole("button", { name: "Light theme" });
  isDark = false;
  await waitFor(() => tellDevice!()); // the page listens a moment after it is drawn
  expect(root.dataset.theme).toBe("light");
});

test("the choice is saved, used before the first paint, and stronger than the device's", async () => {
  sessionEnded("GET me");
  open();
  await screen.findByRole("button", { name: "Log in" });
  await click("Dark theme");
  expect(root.dataset.theme).toBe("dark");
  delete root.dataset.theme;
  startPage(); // the page is loaded again, on a light device
  expect(root.dataset.theme).toBe("dark");
  await click("Light theme");
  expect(root.dataset.theme).toBe("light");
});

test("with storage blocked, both choices still work until the page is closed", async () => {
  vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
    throw new DOMException("blocked", "SecurityError");
  });
  vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
    throw new DOMException("blocked", "SecurityError");
  });
  startPage();
  expect(root.dataset.theme).toBe("light");
  reply("GET me", 200, CLERK);
  open();
  await screen.findByText("Asha Clerk");
  await click("Dark theme");
  expect(root.dataset.theme).toBe("dark");
  await click("Menu");
  expect(root.dataset.menu).toBe("folded");
});

test("the folded menu keeps every name, says that it is folded, and stays so on the next page", async () => {
  reply("GET me", 200, MANAGER);
  reply("GET policies", 200, { items: [] });
  open("/policies");
  const button = await screen.findByRole("button", { name: "Menu" });
  expect(button.getAttribute("aria-expanded")).toBe("true");
  await userEvent.click(button);
  expect(button.getAttribute("aria-expanded")).toBe("false");
  const menu = within(screen.getByRole("navigation", { name: "Main" }));
  for (const link of menu.getAllByRole("link")) {
    expect(link.title).not.toBe("");
    expect(menu.getByRole("link", { name: link.title })).toBe(link);
  }
  browser.go("/nowhere");
  await screen.findByRole("heading", { name: "Page not found" });
  expect(screen.getByRole("button", { name: "Menu" }).getAttribute("aria-expanded")).toBe("false");
  delete root.dataset.menu;
  startPage();
  expect(root.dataset.menu).toBe("folded");
  await click("Menu");
  startPage();
  expect(root.dataset.menu).toBe("open");
});

test("each role sees only its own pages in the menu", async () => {
  reply("GET me", 200, ADMIN);
  open("/nowhere");
  await screen.findByText("Nila Admin");
  const names = screen.getAllByRole("link").map((link) => link.textContent);
  expect(names).toContain("Integrations");
  expect(names).not.toContain("Upload");
});

test("the browser's tab names the page", async () => {
  sessionEnded("GET me");
  open();
  await screen.findByRole("button", { name: "Log in" });
  await waitFor(() => expect(document.title).toBe("Log in · Mizan 360"));
});

test("a page that doesn't exist says so in the tab", async () => {
  reply("GET me", 200, CLERK);
  open("/nowhere");
  await screen.findByRole("heading", { name: "Page not found" });
  await waitFor(() => expect(document.title).toBe("Page not found · Mizan 360"));
});
