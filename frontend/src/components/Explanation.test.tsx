/** The AI's explanation of a result, and what the page says when there is none. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, test } from "vitest";
import { document_, investigation, result, run } from "../fixtures";
import { ADMIN, CLERK, hold, MANAGER, open, refuse, reply, requests } from "../testing";

function show(explanation: unknown, { me = MANAGER, answer = result() }: { me?: unknown; answer?: unknown } = {}) {
  reply("GET me", 200, me);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, answer);
  if (explanation !== undefined) reply("GET investigation", 200, explanation);
  open("/documents/inv-1/result");
}
const card = async () =>
  within((await screen.findByRole("heading", { name: "Explanation" })).closest("section")!);
const part = async (name: string) =>
  within((await screen.findByRole("heading", { name })).parentElement!);
const failed = (error: string) => investigation({ state: "failed", error: error as never, answer: null });

test("the parts stand apart, and each source is a link with a readable name", async () => {
  show(investigation());
  expect((await part("What the rules found")).getByText(/20 more than accepted/)).toBeTruthy();
  const facts = await part("Facts");
  expect(facts.getByText("The invoice bills 120, but 100 were accepted.")).toBeTruthy();
  const links = facts.getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")]);
  expect(links).toEqual([
    ["Reason 1", "/documents/inv-1/result#reason-R1"],
    ["UB-7724, page 1 (changed by a person)", "/documents/inv-1?page=1"],
    ["GRN-778, page 2", "/documents/grn-1?page=2"],
    ["Matching Policy v2, section 5", "/policies/pol-2#section-5"],
  ]);
  const meaning = await part("What it may mean");
  expect(meaning.getByText("The AI's reading")).toBeTruthy();
  const missing = await part("Still missing");
  expect(missing.getByText("The goods receipt for line 3")).toBeTruthy();
  expect(missing.getByText("Whether the other goods were sent.")).toBeTruthy();
  const next = await part("Possible next steps");
  expect(next.getByText("Ask the warehouse what arrived")).toBeTruthy();
  const all = await card();
  expect(all.getByText(/Written by AI from the evidence below. Check it before you decide./)).toBeTruthy();
  expect(all.queryByText(/Keyword search only|Out of date/)).toBeNull();
  expect(document.body.textContent).not.toMatch(/ask_warehouse|number_not_found|qty/);
});

test("a claim without support is in a closed list, with the reason, and never a fact", async () => {
  show(investigation());
  const summary = await screen.findByText("Left out: not supported by the evidence (1)");
  const details = summary.closest("details")!;
  expect(details.open).toBe(false);
  expect(within(details).getByText("The order allows 500.")).toBeTruthy();
  expect(within(details).getByText(/doesn't stand in the evidence it names: 500/)).toBeTruthy();
  expect((await part("Facts")).queryByText("The order allows 500.")).toBeNull();
});

test("one button asks, and a decision can be made while it works", async () => {
  const user = userEvent.setup();
  show(null);
  const button = await screen.findByRole("button", { name: "Explain this result" });
  reply("POST investigation", 202, investigation({ state: "waiting", evidence: null, answer: null }));
  reply("GET investigation", 200, investigation({ state: "waiting", evidence: null, answer: null }));
  button.focus();
  await user.keyboard("{Enter}");
  expect((await screen.findByText(/Mizan is writing the explanation/)).getAttribute("role")).toBe("status");
  expect(requests("POST investigation")).toHaveLength(1);
  expect(requests("GET result")).toHaveLength(1); // the rest of the page isn't loaded again
  const review = screen.getByRole<HTMLButtonElement>("button", { name: "Review and confirm" });
  expect(review.disabled).toBe(false);
  reply("GET investigation", 200, investigation());
  await screen.findByRole("heading", { name: "Facts" });
  expect(screen.queryByText(/is writing the explanation/)).toBeNull();
});

test("a second click while it is sent does nothing", async () => {
  const user = userEvent.setup();
  show(null);
  const answer = hold("POST investigation");
  await user.dblClick(await screen.findByRole("button", { name: "Explain this result" }));
  reply("GET investigation", 200, investigation());
  await answer(202, investigation({ state: "waiting", evidence: null, answer: null }));
  expect(requests("POST investigation")).toHaveLength(1);
});

test.each([
  ["ai_unavailable", /The AI service didn't answer/],
  ["ai_not_configured", /isn't set up yet/],
  ["budget_exceeded", /AI budget reached/],
  ["schema", /couldn't be used/],
  ["worker_crashed", /stopped before it was finished/],
  ["internal_error", /went wrong on our side/],
])("without the AI (%s) the result stays, with Retry", async (error, words) => {
  const user = userEvent.setup();
  show(failed(error));
  const explanation = await card();
  expect(await explanation.findByText("AI explanation unavailable")).toBeTruthy();
  expect(explanation.getByText(words)).toBeTruthy();
  expect(explanation.getByText(/The result of the rules stands/)).toBeTruthy();
  expect((await part("What the rules found")).getByText(/20 more than accepted/)).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Facts" })).toBeNull();
  reply("POST investigation", 202, investigation({ state: "waiting" }));
  reply("GET investigation", 200, investigation());
  await user.click(explanation.getByRole("button", { name: "Retry" }));
  await screen.findByRole("heading", { name: "Facts" });
});

test("not enough evidence says what is missing", async () => {
  const { evidence } = investigation();
  show(investigation({
    state: "insufficient_evidence", answer: null, evidence: { ...evidence!, values: [], policies: [] },
  }));
  expect(await screen.findByText("Not enough evidence to explain this")).toBeTruthy();
  expect((await part("Still missing")).getByText("The goods receipt for line 3")).toBeTruthy();
  expect(screen.queryByText(/Written by AI/)).toBeNull();
});

test("no fact left says so, and shows what was left out", async () => {
  const { answer } = investigation();
  show(investigation({ state: "unusable", answer: { ...answer!, facts: [], interpretation: [] } }));
  expect(await screen.findByText("The AI gave no usable explanation")).toBeTruthy();
  expect(screen.getByText("Left out: not supported by the evidence (1)")).toBeTruthy();
  expect(screen.queryByRole("heading", { name: "Facts" })).toBeNull();
  expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
});

test("a policy search by words only is said", async () => {
  const { evidence } = investigation();
  show(investigation({ evidence: { ...evidence!, keyword_only: true } }));
  expect(await screen.findByText("Keyword search only")).toBeTruthy();
});

test.each([
  ["says the server", investigation({ out_of_date: true }), result()],
  ["shows the result", investigation(), result({ run: run({ id: "run-2" }) })],
])("an old explanation is never shown as current (%s)", async (_, old, answer) => {
  show(old, { answer });
  expect(await screen.findByText("Out of date")).toBeTruthy();
  const closed = screen.getByText("Show the old explanation").closest("details")!;
  expect(closed.open).toBe(false);
  expect(closed.contains(screen.getByText("The invoice bills 120, but 100 were accepted."))).toBe(true);
  expect(screen.getByRole("button", { name: "Explain this result" })).toBeTruthy();
});

test("an admin can read an explanation, but not ask for one", async () => {
  show(null, { me: ADMIN });
  expect(await screen.findByText("Nobody has asked for an explanation.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Explain this result" })).toBeNull();
});

test("a result without reasons has nothing to explain", async () => {
  show(undefined, { me: CLERK, answer: result({ run: run({ outcome: "MATCHED", reasons: [] }) }) });
  await screen.findByText("Everything that was checked agrees.");
  expect(screen.queryByRole("heading", { name: "Explanation" })).toBeNull();
});

test("a refusal is shown, and the page loads the newer state", async () => {
  const user = userEvent.setup();
  show(null);
  refuse("POST investigation", 409, "check_waiting", "Wait for the new result");
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result());
  await user.click(await screen.findByRole("button", { name: "Explain this result" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Wait for the new result");
  await waitFor(() => expect(requests("GET result")).toHaveLength(2));
});

test("if the explanation can't be loaded, the rest of the page still works", async () => {
  reply("GET me", 200, MANAGER);
  reply("GET inv-1", 200, document_());
  reply("GET result", 200, result());
  refuse("GET investigation", 500, "internal_error", "Something went wrong");
  refuse("GET investigation", 500, "internal_error", "Something went wrong");
  open("/documents/inv-1/result");
  expect(await screen.findByRole("radio", { name: "Hold" })).toBeTruthy();
  expect(await (await card()).findByText(/Something went wrong/)).toBeTruthy();
});
