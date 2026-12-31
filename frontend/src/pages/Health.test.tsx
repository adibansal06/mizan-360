/** Health: only for an Admin, and never better than it is. */
import { cleanup, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { ADMIN, MANAGER, open, reply } from "../testing";

const NOW = "2026-12-30T14:10:00Z"; // 7:40 pm in India
const working = (name: string, more = {}) => ({
  name, state: "working", last_ok_at: "2026-12-30T14:08:00Z", problem: null, since: null, ends_at: null, ...more,
});
const calls = (more = {}) => ({
  purpose: "extraction", calls: 64, failed: 2, median_ms: 3400, p95_ms: 7900, input_tokens: 182100,
  output_tokens: 32200, cached_tokens: 0, cost_usd: "0.1384", ...more,
});
const unexpected = (today: number, week: number) => ({ unexpected: { today, week } });
const summary = (more = {}) => ({
  checked_at: NOW,
  services: [working("ai"), working("policy_search"), working("google"), working("jobs")],
  today: [calls()], week: [calls({ calls: 300 })],
  budget: { spent_usd: "0.171", limit_usd: "2.00", used_percent: 8 },
  jobs: { waiting: 1, running: 1, failed_today: 0, oldest_due_s: 4 }, errors: [],
  ...unexpected(0, 0), ...more,
});
function show(more = {}, me: object = ADMIN) {
  reply("GET me", 200, me);
  reply("GET summary", 200, summary(more));
  open("/health");
}
const title = async (name: string) => void (await screen.findByRole("heading", { level: 1, name }));

test("all four work", async () => {
  show();
  await title("Everything is working");
  screen.getByText("System health at 7:40 pm.");
  expect(screen.getAllByText("Working")).toHaveLength(4);
  screen.getByText("1 waiting, for 4 seconds");
  const row = within(screen.getByRole("region", { name: "AI calls" })).getAllByRole("row")[1]!;
  for (const text of ["Reading documents", "3.4 s", "7.9 s", "1,82,100", "$0.14"]) within(row).getByText(text);
  screen.getByText("$0.17");
  await userEvent.click(screen.getByRole("button", { name: "Last 7 days" }));
  screen.getByText("300 calls, 2 failed");
});

test("unexpected errors of the shown period are in the title, and the parts keep their state", async () => {
  show(unexpected(1, 4));
  await title("Working, with 1 unexpected error today");
  expect(screen.getAllByText("Working")).toHaveLength(4);
  await userEvent.click(screen.getByRole("button", { name: "Last 7 days" }));
  await title("Working, with 4 unexpected errors in the last 7 days");
});

test("errors from before today aren't in today's title", async () => {
  show(unexpected(0, 4));
  await title("Everything is working");
});

test("unexpected errors never hide that a part fails, or was never used", async () => {
  const failed = { state: "failing", problem: "timeout", since: NOW };
  const unused = { state: "no_calls", last_ok_at: null };
  show({ services: [working("ai", failed), working("google", unused)], ...unexpected(2, 2) });
  await title("The AI isn't working, with 2 unexpected errors today");
  cleanup();
  show({ services: [working("ai"), working("google", unused)], ...unexpected(2, 2) });
  await title("Working so far, with 2 unexpected errors today");
  cleanup();
  show({ services: [working("ai", unused), working("google", unused)], ...unexpected(2, 2) });
  await title("2 unexpected errors today");
});

test("one that fails is in the title, with what and since when", async () => {
  const failed = { state: "failing", problem: "timeout", since: "2026-12-30T10:42:00Z" };
  show({ services: [working("ai", failed), working("policy_search"), working("google"), working("jobs")] });
  await title("The AI isn't working");
  screen.getByText(/The AI didn't answer in time, since .*, 4:12 pm/);
  expect(screen.queryByText("Everything is working")).toBeNull();
});

test("what was never used isn't called working", async () => {
  const unused = { state: "no_calls", last_ok_at: null };
  show({ services: [working("ai"), working("policy_search", unused), working("google"), working("jobs")] });
  await title("Everything used so far is working");
  screen.getByText("No calls yet");
});

test("Google's test permission shows the day on which it ends", async () => {
  const ends = { ends_at: "2027-01-05T05:00:00Z" };
  show({ services: [working("ai"), working("policy_search"), working("google", ends), working("jobs")] });
  await screen.findByText(/^Ends 5 Jan/);
  screen.getByText(/Connect Google again by 5 Jan/);
});

test("too few calls, and tokens that nobody reported, are said in words", async () => {
  show({ today: [calls({ calls: 1, p95_ms: null, cached_tokens: null, cost_usd: "0.0004" })] });
  await screen.findByText("Too few calls");
  screen.getByText("Not reported");
  screen.getByText("Under $0.01");
});

test("errors say when, where and what", async () => {
  const error = { at: NOW, where: "google_sheet", place: null, what: "server_error", request_id: "ba07ab21" };
  const ours = { at: NOW, where: "background", place: "job:extract", what: "unhandled", request_id: null };
  show({ errors: [error, ours] });
  await screen.findByText("Google had a problem of its own");
  screen.getByText("Google Sheet");
  screen.getByText("ba07ab21");
  screen.getByText("extract");
});

test("only an Admin has this page", async () => {
  show({}, MANAGER);
  await title("Page not found");
  expect(screen.queryByRole("link", { name: "Health" })).toBeNull();
});
