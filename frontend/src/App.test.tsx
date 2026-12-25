import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import {
  browser,
  CLERK,
  logIn,
  MANAGER,
  open,
  refuse,
  reply,
  requests,
  respond,
  sessionEnded,
} from "./testing";

test("a logged-out visitor sees the login page", async () => {
  sessionEnded("GET me");
  open();
  expect(screen.getByRole("status").textContent).toBe("Loading…");
  await screen.findByRole("button", { name: "Log in" });
  expect(screen.queryByRole("navigation")).toBeNull();
  expect(screen.queryByText("Please log in again")).toBeNull();
  expect(screen.getByText("Synthetic demo data")).toBeTruthy();
});

test("login sends the credentials and opens the home page", async () => {
  sessionEnded("GET me");
  reply("POST login", 200, CLERK);
  open();
  await logIn();
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
  expect(screen.getByText("Role: AP Executive")).toBeTruthy();
  expect(await requests("POST login")[0]!.json()).toEqual({
    username: "someone",
    password: "a password",
  });
});

test("login returns to the page that was asked for", async () => {
  sessionEnded("GET me");
  reply("POST login", 200, CLERK);
  open("/some-page?status=open#row-7");
  await logIn();
  await screen.findByRole("heading", { name: "Page not found" });
  expect(browser.url).toBe("/some-page?status=open#row-7");
});

test("an address starting with // can't break the return after login", async () => {
  sessionEnded("GET me");
  reply("POST login", 200, CLERK);
  open("//other.example/x");
  await logIn();
  await screen.findByRole("heading", { name: "Page not found" });
  expect(browser.url).toBe("/other.example/x"); // a browser reads "//" as another website
});

test.each([
  [401, "invalid_credentials", "Wrong username or password"],
  [429, "too_many_attempts", "Too many failed logins. Try again in 15 minutes"],
])("a login refused with %i shows the reason", async (status, code, message) => {
  sessionEnded("GET me");
  refuse("POST login", status, code, message);
  open();
  await logIn();
  // The exact text: a refusal is not our failure, so it has no request ID.
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(requests("POST login")).toHaveLength(1);
  expect(requests("GET me")).toHaveLength(1); // a wrong password is not an expired session
  expect(screen.queryByText("Please log in again")).toBeNull();
});

test("a server that can't be reached is explained, and can be retried", async () => {
  open(); // no reply is queued, so the request fails
  expect((await screen.findByRole("alert")).textContent).toContain("Can't reach the server");
  reply("GET me", 200, CLERK);
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
});

test("a server error is not mistaken for being logged out", async () => {
  for (let attempt = 0; attempt < 2; attempt++) {
    respond("GET me", new Response("<h1>Bad gateway</h1>", { status: 502 }));
  }
  open();
  expect((await screen.findByRole("alert")).textContent).toBe("Something went wrong on our side");
  expect(screen.queryByLabelText("Password")).toBeNull();
});

test("logout sends the CSRF token and forgets everything the user loaded", async () => {
  reply("GET me", 200, CLERK);
  reply("POST logout", 204);
  const queryClient = open();
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
  queryClient.setQueryData(["cases"], ["the clerk's case"]);

  await userEvent.click(screen.getByRole("button", { name: "Log out" }));
  await screen.findByLabelText("Username");
  expect(requests("POST logout")[0]!.headers.get("X-CSRF-Token")).toBe("csrf-token");
  const cached = queryClient.getQueryCache().getAll().map((query) => query.state.data);
  expect(cached).toEqual([null]); // only "nobody is logged in"
  expect(document.body.textContent).not.toContain("Asha");

  reply("POST login", 200, MANAGER);
  await logIn();
  await screen.findByRole("heading", { name: "Welcome, Ravi Manager" });
});

test("logout works when the session has already expired", async () => {
  reply("GET me", 200, CLERK);
  sessionEnded("POST logout");
  open();
  await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
  await screen.findByLabelText("Username");
});

test("a failed logout says the user is still logged in", async () => {
  reply("GET me", 200, CLERK);
  refuse("POST logout", 403, "csrf_failed", "Security check failed. Reload the page and retry");
  open();
  await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
  expect((await screen.findByRole("alert")).textContent).toContain("You are still logged in");
  expect(screen.getByRole("heading", { name: "Welcome, Asha Clerk" })).toBeTruthy();
});

test("the password is not kept in memory after login", async () => {
  sessionEnded("GET me");
  reply("POST login", 200, CLERK);
  const queryClient = open();
  await logIn();
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
  await waitFor(() => expect(queryClient.getMutationCache().getAll()).toEqual([]));
});
