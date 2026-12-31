/** Shared by the tests: a pretend server, and the app opened at a path. */
import { QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, configure, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useLayoutEffect } from "react";
import { MemoryRouter, useLocation, useNavigate } from "react-router";
import { afterEach, beforeEach, vi } from "vitest";
import { App } from "./App";
import { counts, emails, home, linked } from "./fixtures";
import { makeQueryClient } from "./queryClient";

export const CLERK = { id: "1", username: "clerk", display_name: "Asha Clerk", role: "clerk", can_change_password: true };
export const MANAGER = { id: "2", username: "manager", display_name: "Ravi Manager", role: "manager", can_change_password: true };
export const ADMIN = { id: "3", username: "admin", display_name: "Nila Admin", role: "admin", can_change_password: true };

configure({ asyncUtilTimeout: 3000 }); // a failed query waits a second before its retry

type Reply = Response | Promise<Response>;
let sent: { call: string; request: Request }[];
let replies: Record<string, Reply[]>;

function json(status: number, body?: unknown) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Queue the server's next reply to a call such as "GET me". With none queued, the network fails.
 * Only what every page of a kind asks for then has an answer: no invoices on Home, a confirmed
 * vendor without an address, and neither an explanation nor an email yet. */
export function respond(call: string, response: Reply) {
  (replies[call] ??= []).push(response);
}

export function reply(call: string, status: number, body?: unknown) {
  respond(call, json(status, body));
}

export function refuse(call: string, status: number, code: string, message: string) {
  reply(call, status, { error: { code, message, request_id: "req-123", details: null } });
}

export const sessionEnded = (call: string) => refuse(call, 401, "not_logged_in", "Please log in");

/** Keep the next reply to a call waiting, until the returned function sends it. */
export function hold(call: string) {
  let send!: (response: Response) => void;
  respond(call, new Promise<Response>((resolve) => (send = resolve)));
  return (status: number, body?: unknown) =>
    act(async () => {
      send(json(status, body));
      await new Promise((resolve) => setTimeout(resolve, 20)); // let the app react to it
    });
}

/** The requests sent so far for a call such as "GET me". */
export function requests(call: string) {
  return sent.filter((entry) => entry.call === call).map((entry) => entry.request);
}

const USUAL: Record<string, () => unknown> = {
  "GET home": home,
  "GET counts": counts,
  "GET vendors": () => ({ items: [] }),
  "GET vendor": linked,
  "GET investigation": () => null,
  "GET emails": () => emails({ recipients: [] }),
  "GET history": () => ({ items: [] }),
  "GET contacts": () => ({ items: [] }),
};
const usual = (call: string) => (USUAL[call] ? json(200, USUAL[call]()) : undefined);

/** Like the real fetch, an aborted request fails at once and its reply is never seen. */
function pretendFetch(request: Request, init?: RequestInit) {
  const call = `${request.method} ${new URL(request.url).pathname.split("/").pop()}`;
  sent.push({ call, request });
  const next = replies[call]?.shift() ?? usual(call);
  if (!next) return Promise.reject(new TypeError("Failed to fetch"));
  const signal = init?.signal ?? request.signal;
  return new Promise<Response>((resolve, reject) => {
    const abort = () => reject(new DOMException("Aborted", "AbortError"));
    if (signal.aborted) abort();
    signal.addEventListener("abort", abort);
    Promise.resolve(next).then(resolve, reject);
  });
}

beforeEach(() => {
  sent = [];
  replies = {};
  document.cookie = "mizan_csrf=csrf-token";
  vi.stubGlobal("fetch", pretendFetch);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

/** Where the app is now, and a way to move without a menu entry. */
export const browser = { url: "", go: (to: string): void => void to };

function Browser() {
  const { pathname, search, hash } = useLocation();
  const navigate = useNavigate();
  // Not useEffect: that runs a moment later, so a test could see the new screen and the old address.
  useLayoutEffect(() => {
    browser.url = pathname + search + hash;
    browser.go = (to) => act(() => void navigate(to));
  });
  return null;
}

export function open(path = "/") {
  const queryClient = makeQueryClient();
  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <App />
        <Browser />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return queryClient;
}

export async function logIn() {
  await userEvent.type(await screen.findByLabelText("Username"), "someone");
  await userEvent.type(screen.getByLabelText("Password"), "a password");
  await userEvent.click(screen.getByRole("button", { name: "Log in" }));
}

/** The user comes back to this tab, which makes the app reload what it shows. */
export function returnToTab() {
  act(() => void window.dispatchEvent(new Event("visibilitychange")));
}
