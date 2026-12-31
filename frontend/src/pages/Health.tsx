/** Health: is each part working, what does the AI cost, and what went wrong lately. For an Admin. */
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, unwrap } from "../api/client";
import type { components } from "../api/schema";
import { Empty, Loaded } from "../components/states";
import { Badge, Button, Card, NOTE, Page, Row, Table, Td } from "../components/ui";
import { clock, dollars, duration, quantity, recently, seconds, shortDay } from "../format";
import { SERVICE, WENT_WRONG, WHERE } from "../words";

type Schemas = components["schemas"];
type Summary = Schemas["SummaryOut"];
type Service = Schemas["ServiceOut"];
type Calls = Schemas["CallsOut"];
const EVERY_MS = 30_000;

export function Health() {
  const [isWeek, setWeek] = useState(false);
  const summary = useQuery({
    queryKey: ["ops"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/ops/summary", { signal })),
    refetchInterval: EVERY_MS,
  });
  const { data } = summary;
  return (
    <Page
      title={data ? headline(data, isWeek) : "System health"}
      tab="System health"
      below={data && below(data)}
      actions={
        <>
          <Period isChosen={!isWeek} onClick={() => setWeek(false)}>
            Today
          </Period>
          <Period isChosen={isWeek} onClick={() => setWeek(true)}>
            Last 7 days
          </Period>
        </>
      }
    >
      <Loaded query={summary}>
        {(data) => (
          <>
            <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
              {data.services.map((service) => (
                <ServiceCard key={service.name} service={service} summary={data} />
              ))}
            </ul>
            <AiCalls calls={isWeek ? data.week : data.today} isWeek={isWeek} />
            <div className="grid items-stretch gap-5.5 md:grid-cols-2">
              <Budget budget={data.budget} />
              <Jobs jobs={data.jobs} />
            </div>
            <Errors errors={data.errors} />
          </>
        )}
      </Loaded>
    </Page>
  );
}

function Period(props: { isChosen: boolean; onClick: () => void; children: string }) {
  const { isChosen, ...rest } = props;
  return <Button look={isChosen ? "chosen" : "plain"} aria-pressed={isChosen} {...rest} />;
}

/** Never hides that something unexpected went wrong in the shown period. */
function headline({ services, unexpected }: Summary, isWeek: boolean) {
  const count = isWeek ? unexpected.week : unexpected.today;
  const { alone, before } = howTheyAre(services);
  if (count === 0) return alone;
  const when = isWeek ? "in the last 7 days" : "today";
  const errors = `${count} unexpected ${count === 1 ? "error" : "errors"} ${when}`;
  return before ? `${before}, with ${errors}` : errors;
}

/** Never says that all is well when one of them isn't, or was never tried. `before`: in front of the
 * number of errors. */
function howTheyAre(services: Service[]): { alone: string; before?: string } {
  const failing = services.filter(({ state }) => state === "failing");
  const broken =
    failing.length > 1
      ? `${failing.length} parts aren't working`
      : failing[0] && SERVICE[failing[0].name].broken;
  if (broken) return { alone: broken, before: broken };
  const working = services.filter(({ state }) => state === "working");
  if (working.length === 0) return { alone: "Nothing has run yet" };
  return working.length === services.length
    ? { alone: "Everything is working", before: "Working" }
    : { alone: "Everything used so far is working", before: "Working so far" };
}

function below({ checked_at, services }: Summary) {
  const end = services.find(({ ends_at }) => ends_at);
  const again =
    end?.ends_at && (end.state === "failing" ? " Connect Google again." : ` Connect Google again by ${shortDay(end.ends_at)}.`);
  return `System health at ${clock(checked_at)}.${again || ""}`;
}

function ServiceCard({ service, summary }: { service: Service; summary: Summary }) {
  const { name, state, last_ok_at, problem, since, ends_at } = service;
  const { waiting, oldest_due_s } = summary.jobs;
  const badge =
    state === "failing"
      ? ({ label: "Not working", tone: "red" } as const)
      : state === "no_calls"
        ? ({ label: "No calls yet", tone: "grey" } as const)
        : state === "not_connected"
          ? ({ label: "Not connected", tone: "grey" } as const)
          : ends_at
            ? ({ label: `Ends ${shortDay(ends_at)}`, tone: "amber" } as const)
            : ({ label: "Working", tone: "green" } as const);
  const lastAnswer = last_ok_at && `Last ${name === "jobs" ? "finished job" : "answer"} ${duration(last_ok_at, summary.checked_at)} ago`;
  const words =
    name === "jobs" && state !== "failing"
      ? waiting === 0
        ? "None waiting"
        : `${waiting} waiting${oldest_due_s === null ? "" : `, for ${seconds(oldest_due_s)}`}`
      : state === "not_connected"
        ? "The Integrations page connects it"
        : ends_at && state === "working"
          ? "Test permission lasts 7 days"
          : lastAnswer;
  return (
    <li className="rounded-card border border-line bg-card px-4.5 py-4 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base">{SERVICE[name].title}</h2>
        <Badge {...badge} />
      </div>
      {state === "failing" && problem && (
        <p className="mt-1.5">
          {WENT_WRONG[problem](SERVICE[name].who)}
          {since && `, since ${recently(since).replace("Today", "today")}`}.
        </p>
      )}
      {words && <p className={`mt-1.5 ${NOTE}`}>{words}</p>}
    </li>
  );
}

const count = (n: number, one: string) => `${quantity(String(n))} ${n === 1 ? one : `${one}s`}`;
const time = (ms: number | null) =>
  ms === null ? "Not known" : ms < 100 ? "Under 0.1 s" : `${(ms / 1000).toFixed(1)} s`;
const tokens = (n: number | null) => (n === null ? "Not reported" : quantity(String(n)));

function AiCalls({ calls, isWeek }: { calls: Calls[]; isWeek: boolean }) {
  const sum = (field: "calls" | "failed") => calls.reduce((all, each) => all + each[field], 0);
  return (
    <Card
      title="AI calls"
      aside={
        calls.length > 0 && (
          <span className={NOTE}>
            {count(sum("calls"), "call")}, {sum("failed")} failed
          </span>
        )
      }
    >
      {calls.length === 0 ? (
        <Empty message={isWeek ? "No AI calls in the last 7 days." : "No AI calls yet today."} />
      ) : (
        <Table
          label="AI calls"
          columns={[
            "For",
            ...["Calls", "Failed", "Usual time", "95% within", "Tokens in", "Tokens out", "Cached", "Cost"].map(
              (label) => ({ label, number: true }),
            ),
          ]}
        >
          {calls.map((each) => {
            const isSearch = each.purpose === "question" || each.purpose === "document";
            return (
              <Row key={each.purpose}>
                <Td phone="start">{WHERE[each.purpose as Schemas["Where"]] ?? each.purpose}</Td>
                <Td phone="below">
                  {quantity(String(each.calls))}
                  <span className="md:hidden">
                    {each.calls === 1 ? " call" : " calls"}, {each.failed} failed, usually {time(each.median_ms)}
                  </span>
                </Td>
                <Td phone="hidden">{each.failed}</Td>
                <Td phone="hidden">{time(each.median_ms)}</Td>
                <Td phone="hidden">{each.p95_ms === null ? "Too few calls" : time(each.p95_ms)}</Td>
                <Td phone="hidden">{tokens(each.input_tokens)}</Td>
                <Td phone="hidden">{isSearch ? "None" : tokens(each.output_tokens)}</Td>
                <Td phone="hidden">{tokens(each.cached_tokens)}</Td>
                <Td phone="end">{dollars(each.cost_usd)}</Td>
              </Row>
            );
          })}
        </Table>
      )}
    </Card>
  );
}

function Budget({ budget }: { budget: Schemas["BudgetOut"] }) {
  const { spent_usd, limit_usd, used_percent } = budget;
  return (
    <Card title="AI budget today">
      <p>
        <span className="text-title font-bold">{dollars(spent_usd)}</span>{" "}
        <span className={NOTE}>of {dollars(limit_usd)}</span>
      </p>
      <div aria-hidden="true" className="mt-2.5 mb-2 h-2.5 overflow-hidden rounded-full bg-line2">
        <div className="h-full rounded-full bg-pri" style={{ width: `${used_percent}%` }} />
      </div>
      <p className={NOTE}>
        {used_percent >= 100 && "The limit is reached. "}
        What the paid tier would cost. At the limit AI calls stop, and matching and decisions still
        work.
      </p>
    </Card>
  );
}

function Jobs({ jobs }: { jobs: Schemas["JobsOut"] }) {
  const numbers = [
    ["Waiting", jobs.waiting],
    ["Running", jobs.running],
    ["Failed today", jobs.failed_today],
  ] as const;
  return (
    <Card title="Background jobs">
      <dl className="grid grid-cols-3 gap-3">
        {numbers.map(([label, value]) => (
          <div key={label} className="flex flex-col-reverse justify-end">
            <dt className={NOTE}>{label}</dt>
            <dd className="text-title font-bold">{quantity(String(value))}</dd>
          </div>
        ))}
      </dl>
      {jobs.oldest_due_s !== null && (
        <p className={`mt-3 ${NOTE}`}>The oldest has waited for {seconds(jobs.oldest_due_s)}.</p>
      )}
    </Card>
  );
}

function Errors({ errors }: { errors: Schemas["ErrorOut"][] }) {
  return (
    <Card title="Recent errors">
      {errors.length === 0 ? (
        <Empty message="No errors." />
      ) : (
        <Table
          label="Recent errors"
          columns={[
            { label: "When", width: "19%" },
            { label: "Where", width: "24%" },
            { label: "What happened", width: "38%" },
            "Request",
          ]}
        >
          {errors.map((error, n) => (
            <Row key={`${error.at}-${n}`}>
              <Td phone="below">{recently(error.at)}</Td>
              <Td phone="below">
                {WHERE[error.where]}
                {error.place && (
                  <span className={`block break-all ${NOTE}`}>{error.place.replace(/^job:/, "")}</span>
                )}
              </Td>
              <Td phone="top">
                {WENT_WRONG[error.what](
                  error.where.startsWith("google") ? SERVICE.google.who : SERVICE.ai.who,
                )}
              </Td>
              <Td phone="below">
                <span className="md:hidden">Request: </span>
                <code className="text-note break-all">{error.request_id ?? "none"}</code>
              </Td>
            </Row>
          ))}
        </Table>
      )}
    </Card>
  );
}
