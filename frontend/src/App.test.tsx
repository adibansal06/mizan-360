import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { App } from "./App";

const CLERK = { id: "1", username: "clerk", display_name: "Asha Clerk", role: "clerk" };
const MANAGER = { id: "2", username: "manager", display_name: "Ravi Manager", role: "manager" };

let sent: Request[];
let replies: Record<string, Response[]>;

/** Queue the server's next reply to a call such as "GET me". */
function reply(call: string, status: number, body?: unknown) {
  (replies[call] ??= []).push(
    new Response(body === undefined ? null : JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    }),
  );
}

function refuse(call: string, status: number, message: string) {
  reply(call, status, { error: { code: "x", message, request_id: "r", details: null } });
}

beforeEach(() => {
  sent = [];
  replies = {};
  document.cookie = "mizan_csrf=csrf-token";
  vi.stubGlobal("fetch", (request: Request) => {
    sent.push(request);
    const next = replies[`${request.method} ${request.url.split("/").pop()}`]?.shift();
    return next ? Promise.resolve(next) : Promise.reject(new TypeError("Failed to fetch"));
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function open(path = "/") {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
}

async function logIn() {
  await userEvent.type(await screen.findByLabelText("Username"), "clerk");
  await userEvent.type(screen.getByLabelText("Password"), "a password");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

test("a logged-out visitor sees the login page", async () => {
  refuse("GET me", 401, "Please log in");
  open();
  expect(screen.getByRole("status").textContent).toBe("Loading…");
  await screen.findByRole("button", { name: "Log in" });
  expect(screen.queryByRole("navigation")).toBeNull();
  expect(screen.getByText("Synthetic demo data")).toBeTruthy();
});

test("login sends the credentials and opens the home page", async () => {
  refuse("GET me", 401, "Please log in");
  reply("POST login", 200, CLERK);
  open();
  await logIn();
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
  expect(screen.getByText("Role: AP Executive")).toBeTruthy();
  expect(await sent.at(-1)!.json()).toEqual({ username: "clerk", password: "a password" });
});

test("login returns to the page that was asked for", async () => {
  refuse("GET me", 401, "Please log in");
  reply("POST login", 200, CLERK);
  open("/some-page");
  await logIn();
  await screen.findByRole("heading", { name: "Page not found" });
});

test.each([
  [401, "Wrong username or password"],
  [429, "Too many failed logins. Try again in 15 minutes"],
])("a login refused with %i shows the reason", async (status, message) => {
  refuse("GET me", 401, "Please log in");
  refuse("POST login", status, message);
  open();
  await logIn();
  expect((await screen.findByRole("alert")).textContent).toBe(message);
});

test("a server that can't be reached is explained, and can be retried", async () => {
  open(); // no reply is queued, so the request fails
  expect((await screen.findByRole("alert")).textContent).toContain("Can't reach the server");
  reply("GET me", 200, CLERK);
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
});

test("a server error is not mistaken for being logged out", async () => {
  replies["GET me"] = [new Response("<h1>Bad gateway</h1>", { status: 502 })];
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
  expect(sent.at(-1)!.headers.get("X-CSRF-Token")).toBe("csrf-token");
  const cached = queryClient.getQueryCache().getAll().map((query) => query.state.data);
  expect(cached).toEqual([null]); // only "nobody is logged in"
  expect(document.body.textContent).not.toContain("Asha");

  reply("POST login", 200, MANAGER);
  await logIn();
  await screen.findByRole("heading", { name: "Welcome, Ravi Manager" });
});

test("logout works when the session has already expired", async () => {
  reply("GET me", 200, CLERK);
  refuse("POST logout", 401, "Please log in");
  open();
  await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
  await screen.findByLabelText("Username");
});

test("a failed logout says the user is still logged in", async () => {
  reply("GET me", 200, CLERK);
  refuse("POST logout", 403, "Security check failed. Reload the page and retry");
  open();
  await userEvent.click(await screen.findByRole("button", { name: "Log out" }));
  expect((await screen.findByRole("alert")).textContent).toContain("You are still logged in");
  expect(screen.getByRole("heading", { name: "Welcome, Asha Clerk" })).toBeTruthy();
});

test("the password is not kept in memory after login", async () => {
  refuse("GET me", 401, "Please log in");
  reply("POST login", 200, CLERK);
  const queryClient = open();
  await logIn();
  await screen.findByRole("heading", { name: "Welcome, Asha Clerk" });
  await waitFor(() => expect(queryClient.getMutationCache().getAll()).toEqual([]));
});
