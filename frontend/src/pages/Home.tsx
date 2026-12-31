/** What waits for whom (PRD §3 no. 10). Every number comes from one request, counted by the server,
 * and opens the list behind it. */
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { Loaded } from "../components/states";
import { Badge, ButtonLink, Card, LINK, NOTE, Page, Row, Table, Td, type Tone } from "../components/ui";
import { canWork, pageOf, useHome } from "../documents";
import { age, money, today } from "../format";
import { ACTS, STEP, STOPS } from "../words";

type Schemas = components["schemas"];
type HomeData = Schemas["HomeOut"];
type Step = Schemas["Step"];
type Acts = Schemas["Acts"];
type StepCount = Schemas["StepCount"];

const listOf = (filters: Record<string, string | string[]>) => {
  const params = new URLSearchParams({ type: "invoice" });
  for (const [name, value] of Object.entries(filters)) {
    for (const each of [value].flat()) params.append(name, each);
  }
  return `/documents?${params}`;
};
const stepList = ({ step, acts }: StepCount) => listOf({ acts, step, sort: "oldest" });

export function Home({ me }: { me: Me }) {
  const query = useHome();
  const count = (step: Step) => query.data?.steps?.find((each) => each.step === step)?.count;
  const isManager = me.role === "manager";
  let title = "Home";
  if (query.data?.steps && query.data.total !== 0 && canWork(me)) {
    title = isManager ? needs(count("decide") ?? 0) : waits(sum(ofActs(query.data.steps, "ap_executive")));
  }
  return (
    <Page
      title={title}
      tab="Home"
      below={today()}
      actions={
        canWork(me) && (
          <ButtonLink look={isManager ? "plain" : "main"} to="/upload">
            Upload documents
          </ButtonLink>
        )
      }
    >
      <Loaded query={query}>
        {(home) => (home.total === 0 ? <FirstSteps me={me} /> : <Numbers home={home} me={me} />)}
      </Loaded>
    </Page>
  );
}

const needs = (n: number) =>
  n === 0 ? "No invoice needs a decision" : n === 1 ? "1 invoice needs a decision" : `${n} invoices need a decision`;
const waits = (n: number) =>
  n === 0
    ? "No invoice needs the AP team"
    : n === 1
      ? "1 invoice needs the AP team"
      : `${n} invoices need the AP team`;
const invoices = (n: number) => (n === 1 ? "1 invoice" : `${n} invoices`);
const ofActs = (steps: StepCount[], acts: Acts) => steps.filter((each) => each.acts === acts);
const sum = (steps: StepCount[]) => steps.reduce((all, { count }) => all + count, 0);

function FirstSteps({ me }: { me: Me }) {
  const steps = [
    ["Upload the first documents", "A purchase order, its goods receipt and the invoice. PDF, JPG or PNG."],
    ["Check what Mizan has read", "It compares the three, and asks you about every value it isn't sure of."],
    ["Decide", "Clear what matches. A Finance Manager decides about everything else."],
  ];
  return (
    <Card title="Three steps to start">
      <ol className="space-y-4">
        {steps.map(([title, text], n) => (
          <li key={title} className="flex gap-3">
            <span
              aria-hidden="true"
              className="flex size-8 shrink-0 items-center justify-center rounded-full bg-navon font-semibold text-navink"
            >
              {n + 1}
            </span>
            <div>
              <p className="font-semibold">{title}</p>
              <p className="text-mut">{text}</p>
            </div>
          </li>
        ))}
      </ol>
      {!canWork(me) && (
        <p className="mt-4">An AP Executive or a Finance Manager can upload documents.</p>
      )}
    </Card>
  );
}

const missing = <p>This part couldn't be loaded. The rest of the page is right.</p>;

function Numbers({ home, me }: { home: HomeData; me: Me }) {
  const acts = me.role === "manager" ? "finance_manager" : "ap_executive";
  return (
    <>
      {canWork(me) && home.steps && <Cards steps={ofActs(home.steps, acts)} isManager={me.role === "manager"} />}
      <div className={canWork(me) ? "grid gap-5.5 xl:grid-cols-[2.1fr_1fr]" : ""}>
        {canWork(me) && (
          <Card
            title="Your oldest invoices"
            aside={
              <Link to={listOf({ acts, sort: "oldest" })} className={`-my-2.5 inline-flex min-h-11 items-center ${LINK}`}>
                See all
              </Link>
            }
          >
            {home.oldest ? <Oldest items={home.oldest} /> : missing}
          </Card>
        )}
        <Card title="Why invoices are stopped">
          {home.problems ? <Problems problems={home.problems} /> : missing}
        </Card>
      </div>
      <WhoActs home={home} />
      {home.failed.includes("sheet") && <Card title="Google Sheet">{missing}</Card>}
      {home.sheet && <Sheet sheet={home.sheet} />}
    </>
  );
}

const CARD_LOOK: Partial<Record<Step, { look: string; hint: string }>> = {
  clear: { look: "border-grnbd bg-grnbg text-grnink", hint: "Everything agrees" },
  check_values: { look: "border-ambbd bg-ambbg text-ambink", hint: "Mizan isn't sure of a value" },
  missing_document: { look: "border-edge bg-grybg text-gryink", hint: "Upload it, or ask for it" },
  unread: { look: "border-redbd bg-redbg text-redink", hint: "Retry, or upload a clearer copy" },
  decide: { look: "border-redbd bg-redbg text-redink", hint: "Approve, hold or reject" },
  confirm_vendor: { look: "border-ambbd bg-ambbg text-ambink", hint: "Invoices from a new vendor" },
  on_hold: { look: "border-edge bg-grybg text-gryink", hint: "A person stopped these" },
};
const CARD_ORDER = Object.keys(CARD_LOOK) as Step[];

function Cards({ steps, isManager }: { steps: StepCount[]; isManager: boolean }) {
  const inOrder = steps.toSorted((a, b) => CARD_ORDER.indexOf(a.step) - CARD_ORDER.indexOf(b.step));
  return (
    <ul
      aria-label="Waiting for your role"
      className={`grid gap-2.5 md:gap-3 ${isManager ? "md:grid-cols-3" : "grid-cols-2 xl:grid-cols-4"}`}
    >
      {inOrder.map((each) => (
        <li key={each.step} className="flex">
          <Link
            to={stepList(each)}
            className={`w-full rounded-card border px-4 py-3.5 no-underline hover:brightness-95 md:px-5 md:py-4.5 ${CARD_LOOK[each.step]?.look}`}
          >
            <span className="block font-semibold">{STEP[each.step].label}</span>
            <span className="block text-count font-bold">{each.count}</span>
            <span className="block text-note">{CARD_LOOK[each.step]?.hint}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function Oldest({ items }: { items: Schemas["ListedDocument"][] }) {
  if (items.length === 0) return <p className="text-mut">Nothing waits for you.</p>;
  const columns = [
    { label: "Invoice", width: "36%" },
    "State",
    { label: "Amount", number: true },
    { label: "Age", number: true },
  ];
  return (
    <Table label="Your oldest invoices" columns={columns}>
      {items.map((item) => (
        <Row key={item.id} isLink>
          <Td phone="start">
            <Link to={pageOf(item)} className={`font-semibold after:absolute after:inset-0 ${LINK}`}>
              {item.document_number ?? item.file_name}
            </Link>
            <span className="block text-note font-normal text-mut">{item.vendor}</span>
          </Td>
          <Td phone="last">
            <Badge {...stateOf(item)} />
          </Td>
          <Td phone="end">{item.total ? money(item.total, item.currency) : "—"}</Td>
          <Td phone="lastEnd">{age(item.created_at)}</Td>
        </Row>
      ))}
    </Table>
  );
}

/** These differ for sure. The others are only not certain or not complete. */
const DIFFERS: unknown[] = ["billed_above_accepted", "billed_above_ordered", "price", "sums"];
function stateOf({ step, problem }: Schemas["ListedDocument"]): { label: string; tone: Tone } {
  if (!problem) return STEP[step ?? "reading"];
  return { label: STOPS[problem], tone: DIFFERS.includes(problem) ? "red" : "amber" };
}

function Problems({ problems }: { problems: Schemas["ProblemCount"][] }) {
  if (problems.length === 0) return <p className="text-mut">No invoice is stopped.</p>;
  const most = Math.max(...problems.map(({ count }) => count));
  return (
    <>
      <p className={`-mt-3 mb-2 ${NOTE}`}>One invoice can have several reasons.</p>
      <ul>
        {problems.map(({ problems: kinds, count }) => (
          <li key={kinds.join()}>
            <Link
              to={listOf({ problem: kinds, sort: "oldest" })}
              className="block rounded-control py-2 text-ink no-underline hover:bg-hov"
            >
              <span className="flex justify-between gap-3">
                {kinds.length === 1 ? STOPS[kinds[0]!] : STOPS.other}
                <strong>{count}</strong>
              </span>
              <span aria-hidden="true" className="mt-1 block h-1.75 rounded-full bg-soft">
                <span
                  className="block h-full rounded-full bg-pri"
                  style={{ width: `${(count / most) * 100}%` }}
                />
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </>
  );
}

const COLOUR: Record<Acts, string> = {
  ap_executive: "bg-w1",
  finance_manager: "bg-w2",
  supplier: "bg-w3",
  nobody: "bg-w4",
};

function WhoActs({ home: { total, steps, stopped } }: { home: HomeData }) {
  if (!steps || total === null) return <Card title="All invoices, by who acts next">{missing}</Card>;
  const groups = (Object.keys(COLOUR) as Acts[]).map((acts) => {
    const own = ofActs(steps, acts);
    return { acts, own, count: sum(own) };
  });
  return (
    <Card title={`All ${invoices(total)}, by who acts next`} aside={stopped && <Stopped {...stopped} />}>
      <div aria-hidden="true" className="flex h-5.5 gap-0.75 overflow-hidden rounded-md">
        {groups
          .filter(({ count }) => count > 0)
          .map(({ acts, count }) => (
            <span key={acts} className={COLOUR[acts]} style={{ flex: count }} />
          ))}
      </div>
      <div className="mt-3 grid grid-cols-2 gap-x-5 gap-y-4 xl:grid-cols-4">
        {groups.map(({ acts, own, count }) => (
          <section key={acts} aria-label={ACTS[acts]}>
            <h3 className="flex min-h-10 items-center gap-2 text-base">
              <span aria-hidden="true" className={`size-3 shrink-0 rounded-sm ${COLOUR[acts]}`} />
              <span className="grow">{ACTS[acts]}</span>
              {count}
            </h3>
            <ul>
              {own.map((each) => (
                <li key={each.step} className="border-t border-line2">
                  <Counted to={stepList(each)} count={each.count}>
                    {STEP[each.step].label}
                  </Counted>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </Card>
  );
}

function Counted(props: { to: string; count: number; children: ReactNode }) {
  return (
    <Link
      to={props.to}
      className="flex min-h-11 items-center justify-between gap-2 text-note text-nav no-underline hover:underline"
    >
      <span>{props.children}</span>
      <strong className="text-ink">{props.count}</strong>
    </Link>
  );
}

/** What the invoices ask for, as printed. Never money saved. */
function Stopped({ count, totals, without_total }: Schemas["StoppedOut"]) {
  if (count === 0) return <p className={NOTE}>No invoice is stopped</p>;
  const amounts = totals.map(({ amount, currency }) => money(amount, currency)).join(" and ");
  return (
    <p className={NOTE}>
      {amounts && <strong className="text-ink">{amounts}</strong>}
      {amounts && " on "}
      {count === 1 ? "1 stopped invoice" : `${count} stopped invoices`}
      {without_total > 0 && (amounts ? `, ${without_total} of them without a certain total` : " without a certain total")}
    </p>
  );
}

function Sheet({ sheet: { needs_choice, not_written } }: { sheet: Schemas["SheetOut"] }) {
  return (
    <section
      aria-label="Google Sheet"
      className="flex flex-wrap items-center justify-between gap-x-8 gap-y-1 rounded-card border border-line bg-card p-5 shadow-xs max-md:flex-col max-md:items-start"
    >
      <h2>Google Sheet</h2>
      {needs_choice === 0 && not_written === 0 && <p className="text-mut">Every decision is written.</p>}
      {needs_choice > 0 && (
        <Link to={listOf({ sheet: "needs_choice" })} className={`py-1.5 ${LINK}`}>
          <strong>{needs_choice}</strong> {needs_choice === 1 ? "conflict needs" : "conflicts need"} a choice
        </Link>
      )}
      {not_written > 0 && (
        <Link to={listOf({ sheet: "not_written" })} className={`py-1.5 ${LINK}`}>
          <strong>{not_written}</strong> {not_written === 1 ? "decision" : "decisions"} not written yet
        </Link>
      )}
    </section>
  );
}
