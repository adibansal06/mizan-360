/** What the user sees when a request fails, a page crashes, or the session ends (G1, G2, 401). */
import { onlineManager, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api, unwrap } from "./api/client";
import { Empty, ErrorState, Loading } from "./components/states";
import {
  browser,
  CLERK,
  hold,
  logIn,
  MANAGER,
  open,
  refuse,
  reply,
  requests,
  respond,
  returnToTab,
  sessionEnded,
} from "./testing";

let homeCrashes: Error | undefined;
let loginCrashes: Error | undefined;

// The app has no page that loads or saves yet, so this one stands in for Home.
vi.mock("./pages/Home", () => ({ Home: () => <CasesPage /> }));
vi.mock("./pages/Login", async (original) => {
  const { Login } = await original<typeof import("./pages/Login")>();
  return {
    Login: (props: { expired: boolean }) => {
      if (loginCrashes) throw loginCrashes;
      return <Login {...props} />;
    },
  };
});

type Call = (path: string) => Promise<{ data?: string[]; response: Response }>;
const get = api.GET as unknown as Call; // made-up paths, which the generated types don't have
const post = api.POST as unknown as Call;

function CasesPage() {
  if (homeCrashes) throw homeCrashes;
  const queryClient = useQueryClient();
  const cases = useQuery({ queryKey: ["cases"], queryFn: () => unwrap(get("/api/v1/cases")) });
  const save = useMutation({
    mutationFn: () => unwrap(post("/api/v1/save")),
    onSuccess: (saved) => queryClient.setQueryData(["cases"], saved),
  });
  return (
    <>
      <label>
        Note <input />
      </label>
      <button onClick={() => save.mutate()}>Save</button>
      {save.error && <p>Not saved</p>}
      {cases.isPending ? (
        <Loading />
      ) : cases.error ? (
        <ErrorState error={cases.error} onRetry={() => void cases.refetch()} />
      ) : (
        <ul>{cases.data?.map((name) => <li key={name}>{name.trim()}</li>)}</ul>
      )}
    </>
  );
}

const PAGE = "/?status=open#row-7";
const ASHAS = ["Asha's case"];
const RAVIS = ["Ravi's case"];
const pageText = () => document.body.textContent;
const alertText = async () => (await screen.findByRole("alert")).textContent;
const click = (name: string) => userEvent.click(screen.getByRole("button", { name }));

function failTwice(send: () => void) {
  send();
  send(); // a query is tried again once
}

async function openAsAsha(path = "/") {
  reply("GET me", 200, CLERK);
  reply("GET cases", 200, ASHAS);
  const queryClient = open(path);
  await screen.findByText("Asha's case");
  return queryClient;
}

beforeEach(() => {
  homeCrashes = loginCrashes = undefined;
});
afterEach(() => onlineManager.setOnline(true));

// --- A request fails ---

test("a server error shows its request ID, and Try again recovers", async () => {
  reply("GET me", 200, CLERK);
  failTwice(() => refuse("GET cases", 500, "internal_error", "Something went wrong on our side"));
  open();
  expect(await alertText()).toBe("Something went wrong on our sideRequest ID: req-123");
  expect(requests("GET cases")).toHaveLength(2);

  reply("GET cases", 200, ASHAS);
  await click("Try again");
  await screen.findByText("Asha's case");
  expect(screen.queryByRole("alert")).toBeNull();
});

test("the request ID comes from the header when the body has none", async () => {
  reply("GET me", 200, CLERK);
  failTwice(() =>
    respond("GET cases", new Response("oops", { status: 500, headers: { "X-Request-ID": "h-9" } })),
  );
  open();
  expect(await alertText()).toBe("Something went wrong on our sideRequest ID: h-9");
});

test("a failure that never reached Mizan shows no request ID", async () => {
  reply("GET me", 200, CLERK);
  open(); // no reply is queued for the cases, so the network fails
  expect(await alertText()).toBe("Can't reach the server. Check your connection and try again");
  expect(requests("GET cases")).toHaveLength(2);

  failTwice(() => respond("GET cases", new Response("<h1>Bad gateway</h1>", { status: 502 })));
  await click("Try again");
  await waitFor(async () => expect(await alertText()).toBe("Something went wrong on our side"));
});

test.each([
  [401, "not_logged_in", "Please log in"],
  [403, "forbidden", "Your role doesn't allow this"],
])("a %i shows its reason without a request ID, and isn't retried", async (status, code, reason) => {
  reply("GET me", 200, CLERK);
  reply("GET me", 200, CLERK); // after the 401: still logged in, so the page stays
  refuse("GET cases", status, code, reason);
  open();
  expect(await alertText()).toBe(reason);
  await new Promise((resolve) => setTimeout(resolve, 1200)); // longer than the wait for a retry
  expect(requests("GET cases")).toHaveLength(1);
});

test("a server error at login shows its request ID", async () => {
  sessionEnded("GET me");
  refuse("POST login", 500, "internal_error", "Something went wrong on our side");
  open();
  await logIn();
  expect(await alertText()).toBe("Something went wrong on our sideRequest ID: req-123");
});

test("a failed change is never sent again by itself", async () => {
  await openAsAsha();
  refuse("POST save", 500, "internal_error", "Something went wrong on our side");
  await click("Save");
  await screen.findByText("Not saved");
  expect(requests("POST save")).toHaveLength(1);
});

test("offline is an error at once, and a change isn't kept to send later", async () => {
  await openAsAsha();
  onlineManager.setOnline(false);
  await click("Save"); // nothing is queued, so the network fails
  await screen.findByText("Not saved");
  onlineManager.setOnline(true);
  await screen.findByText("Not saved");
  expect(requests("POST save")).toHaveLength(1);
});

test("a page opened offline says so, and loads by itself once back online", async () => {
  reply("GET me", 200, CLERK);
  onlineManager.setOnline(false);
  open();
  expect(await alertText()).toContain("Can't reach the server");
  reply("GET me", 200, CLERK);
  reply("GET cases", 200, ASHAS);
  onlineManager.setOnline(true);
  await screen.findByText("Asha's case");
});

test("a bug's own message is never shown", () => {
  render(<ErrorState error={new TypeError("x is undefined")} onRetry={() => {}} />);
  expect(screen.getByRole("alert").textContent).toBe("Something went wrong on our side");
});

test("the empty state says what is missing", () => {
  render(<Empty message="No cases yet" />);
  expect(screen.getByText("No cases yet")).toBeTruthy();
});

// --- A page crashes ---

test("a page that crashes leaves the menu and Log out working", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  homeCrashes = new Error("secret detail");
  reply("GET me", 200, CLERK);
  open();
  expect(await alertText()).toBe("Something went wrong on our side");
  expect(pageText()).not.toContain("secret detail");
  expect(screen.getByRole("navigation")).toBeTruthy();

  browser.go("/other");
  await screen.findByRole("heading", { name: "Page not found" });
  expect(screen.queryByRole("alert")).toBeNull();

  await userEvent.click(screen.getByRole("link", { name: "Home" }));
  await screen.findByRole("alert"); // still broken
  homeCrashes = undefined;
  reply("GET cases", 200, ASHAS);
  await click("Try again");
  await screen.findByText("Asha's case");

  reply("POST logout", 204);
  await click("Log out");
  await screen.findByLabelText("Password");
});

test("Try again after a crash loads fresh data, not the data that caused it", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  reply("GET me", 200, CLERK);
  reply("GET cases", 200, [null]); // the page can't handle this
  open();
  await screen.findByRole("alert");
  reply("GET cases", 200, ASHAS);
  await click("Try again");
  await screen.findByText("Asha's case");
});

test("a crash outside the page shows the outer boundary", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  loginCrashes = new Error("secret detail");
  sessionEnded("GET me");
  open();
  expect(await alertText()).toBe("Something went wrong on our side");
  expect(pageText()).not.toContain("secret detail");
  expect(screen.queryByRole("navigation")).toBeNull();

  loginCrashes = undefined;
  sessionEnded("GET me");
  await click("Try again");
  await screen.findByLabelText("Password");
});

// --- The session ends ---

test.each([
  ["loading", "GET cases", () => Promise.resolve(returnToTab())],
  ["saving", "POST save", () => click("Save")],
])("a session that ends while %s leads to login, then back", async (_, call, act) => {
  await openAsAsha(PAGE);
  if (call === "GET cases") reply("GET me", 200, CLERK); // asked at the same time; still logged in
  sessionEnded(call);
  sessionEnded("GET me");
  await act();
  await screen.findByText("Please log in again");
  await waitFor(() => expect(browser.url).toBe("/login"));

  // A wrong password keeps its own message.
  refuse("POST login", 401, "invalid_credentials", "Wrong username or password");
  await logIn();
  expect(await alertText()).toBe("Wrong username or password");

  reply("POST login", 200, CLERK);
  reply("GET cases", 200, ASHAS);
  await logIn();
  await screen.findByText("Asha's case");
  await waitFor(() => expect(browser.url).toBe(PAGE));
});

test("only not_logged_in asks again who is logged in, and that answer decides", async () => {
  await openAsAsha();
  refuse("POST save", 401, "invalid_api_key", "The API key isn't valid");
  await click("Save");
  await screen.findByText("Not saved");
  expect(requests("GET me")).toHaveLength(1);

  sessionEnded("POST save");
  reply("GET me", 200, CLERK); // the session is fine after all
  await click("Save");
  await waitFor(() => expect(requests("GET me")).toHaveLength(2));
  await screen.findByText("Not saved");
  expect(screen.getByText("Asha's case")).toBeTruthy();
  await waitFor(() => expect(browser.url).toBe("/"));
});

test.each([
  ["a logout", () => reply("POST logout", 204)],
  ["a logout after the session had ended", () => sessionEnded("POST logout")],
])("after %s, the next login starts on Home", async (_, answer) => {
  reply("GET me", 200, CLERK);
  open("/some-page?status=open");
  await screen.findByRole("heading", { name: "Page not found" });
  answer();
  await click("Log out");
  await screen.findByLabelText("Password");
  expect(screen.queryByText("Please log in again")).toBeNull();

  reply("POST login", 200, MANAGER);
  reply("GET cases", 200, RAVIS);
  await logIn();
  await screen.findByText("Ravi Manager");
  await waitFor(() => expect(browser.url).toBe("/"));
});

// --- Another person uses the same browser ---

/** Ravi is in, his cases haven't arrived: nothing of Asha's may be on the screen. */
async function expectNothingOfAshas() {
  await screen.findByText("Ravi Manager");
  await screen.findByText("Loading…");
  expect(pageText()).not.toContain("Asha");
}

test("after a session ends, the next user never sees the last one's data", async () => {
  await openAsAsha();
  sessionEnded("POST save");
  sessionEnded("GET me");
  await click("Save");
  await screen.findByText("Please log in again");

  reply("POST login", 200, MANAGER);
  const sendRavis = hold("GET cases");
  await logIn();
  await expectNothingOfAshas();
  await sendRavis(200, RAVIS);
  expect(pageText()).toContain("Ravi's case");
});

test("a login clears anything left over, and a late /auth/me can't undo it", async () => {
  sessionEnded("GET me");
  const queryClient = open();
  await screen.findByLabelText("Password");
  queryClient.setQueryData(["cases"], ASHAS);
  const sendOldMe = hold("GET me");
  returnToTab();

  reply("POST login", 200, MANAGER);
  const sendRavis = hold("GET cases");
  await logIn();
  await expectNothingOfAshas();
  await sendOldMe(401, { error: { code: "not_logged_in", message: "Please log in" } });
  await expectNothingOfAshas();
  await sendRavis(200, RAVIS);
  expect(pageText()).toContain("Ravi's case");
});

test("a login from another tab replaces everything on the screen", async () => {
  await openAsAsha();
  await userEvent.type(screen.getByLabelText("Note"), "typed by Asha");
  const sendAshas = hold("GET cases");
  const sendAshasSave = hold("POST save");
  await click("Save");

  reply("GET me", 200, MANAGER);
  const sendRavis = hold("GET cases");
  returnToTab(); // asks for "me" and the cases again
  await expectNothingOfAshas();
  expect(screen.getByLabelText<HTMLInputElement>("Note").value).toBe("");

  // Late replies to Asha's requests must not put her data back.
  await sendAshas(200, ASHAS);
  await sendAshasSave(200, ASHAS);
  await expectNothingOfAshas();
  await sendRavis(200, RAVIS);
  expect(pageText()).toContain("Ravi's case");
  expect(pageText()).not.toContain("Asha");
});
