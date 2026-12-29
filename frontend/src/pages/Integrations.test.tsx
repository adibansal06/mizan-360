/** The Integrations page: connecting Google. */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test, vi } from "vitest";
import type { components } from "../api/schema";
import { leave } from "../integrations";
import { ADMIN, CLERK, MANAGER, open, refuse, reply, requests } from "../testing";

type Google = components["schemas"]["GoogleOut"];

const google = (changes: Partial<Google> = {}): Google => ({
  set_up: true,
  missing_settings: [],
  state: "connected",
  account: "owner@example.com",
  connected_at: "2026-12-29T05:00:00Z",
  connected_by: "Nila Admin",
  ends_at: "2027-01-05T05:00:00Z",
  ends_soon: false,
  ...changes,
});
const NOT_CONNECTED = google({
  state: "not_connected", account: null, connected_at: null, connected_by: null, ends_at: null,
});

function show(answer: Google, path = "/integrations") {
  reply("GET me", 200, ADMIN);
  reply("GET google", 200, answer);
  open(path);
}
const button = (name: string) => screen.queryByRole("button", { name });
const text = () => document.body.textContent;

test("connecting leaves for Google's page", async () => {
  const left = vi.spyOn(leave, "to").mockImplementation(() => undefined);
  show(NOT_CONNECTED);
  reply("POST connect", 200, { url: "https://accounts.google.com/x" });
  await userEvent.click(await screen.findByRole("button", { name: "Connect Google" }));
  await waitFor(() => expect(left).toHaveBeenCalledWith("https://accounts.google.com/x"));
  expect(button("Disconnect")).toBeNull();
});

test("it shows which account is connected, by whom and since when", async () => {
  show(google());
  await screen.findByText("owner@example.com");
  expect(text()).toMatch(/Connected by Nila Admin on 29 Dec 2026/);
  expect(text()).not.toContain("7 days");
  expect(button("Reconnect")).toBeTruthy();
});

test("a permission that ends soon, and one that has ended", async () => {
  show(google({ ends_soon: true }));
  await screen.findByText(/ends after 7 days: this one on 5 Jan 2027/);
});

test("a permission that has ended", async () => {
  show(google({ state: "needs_reconnect" }));
  await screen.findByText(/no longer accepts the permission. Decisions are still saved/);
});

test("without settings it says so, names them, and offers nothing", async () => {
  show({ ...NOT_CONNECTED, set_up: false, missing_settings: ["TOKEN_ENCRYPTION_KEY"] });
  await screen.findByText(/Google isn't set up on this server/);
  expect(text()).toContain("TOKEN_ENCRYPTION_KEY");
  expect(button("Connect Google")).toBeNull();
});

test("a missing permission is named", async () => {
  show(NOT_CONNECTED, "/integrations?google=missing_permission&missing=drive.file");
  await screen.findByText(/a permission was unticked/);
  expect(text()).toContain("Missing: open the spreadsheet that you choose.");
});

test("made-up words in the address show nothing", async () => {
  show(NOT_CONNECTED, "/integrations?google=You+won&missing=constructor");
  await screen.findByText("Not connected");
  expect(text()).not.toContain("You won");
});

test("disconnecting asks once, and says why it failed", async () => {
  show(google());
  await userEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
  expect(requests("POST disconnect")).toHaveLength(0);
  refuse("POST disconnect", 503, "google_unavailable", "Google didn't answer. Nothing has changed");
  reply("GET google", 200, google());
  await userEvent.click(screen.getByRole("button", { name: "Yes, disconnect" }));
  await screen.findByText(/Nothing has changed/);
});

test.each([CLERK, MANAGER])("$role can't open it, and doesn't see it in the menu", async (me) => {
  reply("GET me", 200, me);
  open("/integrations");
  await screen.findByText(/Only an admin can connect/);
  expect(screen.queryByRole("link", { name: "Integrations" })).toBeNull();
  expect(requests("GET google")).toHaveLength(0);
});
