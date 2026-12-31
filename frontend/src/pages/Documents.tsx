import { useId, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useSearchParams } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { Icon } from "../components/icons";
import { Empty, Loaded } from "../components/states";
import { Badge, Button, ButtonLink, INPUT, LINK, NOTE, Page, Row, Table, Td, type Column } from "../components/ui";
import { canWork, pageOf, useCounts, useDocuments, useVendorOptions, type Filters } from "../documents";
import { day, money, shortDay } from "../format";
import { initials } from "../Shell";
import { ACTS, DECISION, isFinal, OUTCOME, outcomeWords, SHEET, STATUS, STEP, STOPS, TYPE } from "../words";

type Schemas = components["schemas"];
type Item = Schemas["ListedDocument"];
type Tab = Schemas["DocumentType"] | "all";
type Problem = Schemas["StoppedBy"];

/** A real day such as 2026-12-31, or nothing: a broken link must not break the page. */
const dayIn = (value: string | null) =>
  value && new Date(value).toJSON()?.startsWith(`${value}T`) ? value : undefined;

/** "From 1 Dec 2026 to 31 Dec 2026", or only one of the two. */
const between = (from?: string | null, to?: string | null) =>
  from && from === to
    ? `on ${day(from)}`
    : [from && `from ${day(from)}`, to && `to ${day(to)}`].filter(Boolean).join(" ");

/** The value, if it is one that this page knows. */
const known = <T extends string>(words: Record<T, unknown>, value: string | null) =>
  value !== null && value in words ? (value as T) : undefined;

const SORT: Record<Schemas["Sort"], string> = {
  newest: "Newest first",
  oldest: "Oldest first",
  vendor: "Vendor, A to Z",
};
const TABS: Record<Tab, { long: string; short: string; many: string; one: string }> = {
  all: { long: "All documents", short: "All", many: "documents", one: "document" },
  invoice: { long: "Invoices", short: "Invoices", many: "invoices", one: "invoice" },
  purchase_order: { long: "Purchase orders", short: "Orders", many: "purchase orders", one: "purchase order" },
  goods_receipt: { long: "Goods receipts", short: "Receipts", many: "goods receipts", one: "goods receipt" },
  credit_note: { long: "Credit notes", short: "Credits", many: "credit notes", one: "credit note" },
};
/** In links from Ask Mizan. Each shows as a label that can be removed. */
const DAYS = ["uploaded_from", "uploaded_to", "dated_from", "dated_to"] as const;
const ONLY_INVOICES = ["acts", "step", "problem", "sheet", "order", ...DAYS];
const SEVERAL = "several"; // the last bar on Home stands for more than one problem
const LABELS_OF_STATUS = Object.fromEntries(
  Object.entries(STATUS).map(([status, { label }]) => [status, label]),
);
/** Everything that narrows the list. The tab and the order aren't filters. */
const FILTERS = ["q", "vendor", "status", "outcome", ...ONLY_INVOICES];

/** The tab, the search, the filters, the order and the page are in the address, so Back and a
 * shared link work. */
export function Documents({ me }: { me: Me }) {
  const [params, setParams] = useSearchParams();
  const state = useLocation().state as { earlier?: string[] } | null;
  const earlier = state?.earlier ?? []; // the cursors of the pages before this one
  const cursor = params.get("cursor") ?? "";
  const type = known(TYPE, params.get("type"));
  const tab: Tab = type ?? (ONLY_INVOICES.some((name) => params.has(name)) ? "invoice" : "all");

  const problems = params.getAll("problem").filter((each): each is Problem => each in STOPS);
  const kept: Filters = {
    q: params.get("q") || undefined,
    vendor_id: params.get("vendor") || undefined,
    status: known(STATUS, params.get("status")),
    outcome: known(OUTCOME, params.get("outcome")),
    problem: problems.length > 0 ? problems : undefined,
    sheet: known(SHEET, params.get("sheet")),
    order_number: params.get("order") || undefined,
    ...Object.fromEntries(DAYS.map((name) => [name, dayIn(params.get(name))])),
  };
  const counts = useCounts(kept);
  const step = known(STEP, params.get("step"));
  const acts =
    known(ACTS, params.get("acts")) ??
    counts.data?.steps.find((each) => each.step === step)?.acts; // a link can name only the step
  const sort = known(SORT, params.get("sort")) ?? "newest";
  const query = useDocuments({
    ...kept,
    doc_type: tab === "all" ? undefined : tab,
    acts,
    step,
    sort,
    cursor: cursor || undefined,
  });

  /** The results are different then, so start on their first page. */
  function change(changes: Record<string, string | string[]>) {
    const next = new URLSearchParams(params);
    next.delete("cursor");
    for (const [name, value] of Object.entries(changes)) {
      next.delete(name);
      for (const each of [value].flat()) if (each) next.append(name, each);
    }
    return next;
  }
  const set = (changes: Record<string, string | string[]>) => setParams(change(changes));
  const nothing = (names: string[]) => Object.fromEntries(names.map((name) => [name, ""]));

  function openTab(to: Tab) {
    const isInvoice = to === "invoice" || tab === "invoice"; // each side has filters of its own
    const lost = isInvoice ? ["status", "outcome", ...ONLY_INVOICES] : ["outcome"];
    return `?${change({ ...nothing(to === tab ? [] : lost), type: to === "all" ? "" : to })}`;
  }

  function turnTo(page: string, before: string[]) {
    const next = new URLSearchParams(params);
    if (page) next.set("cursor", page);
    else next.delete("cursor");
    setParams(next, { state: { earlier: before } });
  }

  const labels: [names: string | string[], label: string][] = [];
  if (kept.outcome) labels.push(["outcome", `Result: ${OUTCOME[kept.outcome].label}`]);
  if (kept.status && tab === "invoice") labels.push(["status", `State: ${STATUS[kept.status].label}`]);
  if (kept.sheet) labels.push(["sheet", SHEET[kept.sheet]]);
  if (kept.order_number) labels.push(["order", `Order: ${kept.order_number}`]);
  const uploaded = between(kept.uploaded_from, kept.uploaded_to);
  if (uploaded) labels.push([["uploaded_from", "uploaded_to"], `Uploaded ${uploaded}`]);
  const dated = between(kept.dated_from, kept.dated_to);
  if (dated) labels.push([["dated_from", "dated_to"], `Date on the invoice: ${dated}`]);

  const ofType = (each: Tab) =>
    each === "all"
      ? counts.data?.all
      : counts.data?.types.find(({ doc_type }) => doc_type === each)?.count;
  const tabs = (Object.keys(TABS) as Tab[]).filter(
    (each) => each !== "credit_note" || tab === each || ofType(each) !== undefined,
  );
  const has = (names: string[]) => names.some((name) => params.get(name));
  const isFiltered = has(FILTERS);
  const onlyTheStep = !has(FILTERS.filter((name) => name !== "acts" && name !== "step"));
  // The numbers on the tabs are what the search and the vendor leave.
  const isNarrower = has(FILTERS.filter((name) => name !== "q" && name !== "vendor"));

  return (
    <Page
      title="Documents"
      actions={
        canWork(me) && (
          <ButtonLink look="main" to="/upload">
            Upload documents
          </ButtonLink>
        )
      }
    >
      <section
        aria-label={TABS[tab].long}
        className="min-w-0 rounded-card border border-line bg-card shadow-xs"
      >
        <nav aria-label="Type of document" className="flex border-b border-line px-1 md:px-3">
          {tabs.map((each) => (
            <Link
              key={each}
              to={openTab(each)}
              aria-current={each === tab ? "page" : undefined}
              className="-mb-px flex min-h-13.5 grow items-center justify-center gap-2 border-b-3 border-transparent px-2 font-semibold text-nav no-underline hover:text-ink aria-[current]:border-pri aria-[current]:text-navink md:grow-0 md:px-3.25"
            >
              <span className="max-md:hidden">{TABS[each].long}</span>
              <span className="md:hidden">{TABS[each].short}</span>
              {ofType(each) !== undefined && (
                <span
                  className={`rounded-full px-2.5 text-label max-md:hidden ${each === tab ? "bg-navon" : "bg-soft"}`}
                >
                  {ofType(each)}
                </span>
              )}
            </Link>
          ))}
        </nav>
        <div className="p-5 pt-4">
          <div
            className={`grid grid-cols-2 items-end gap-3 ${tab === "invoice" ? "md:grid-cols-3 xl:grid-cols-[1.25fr_1fr_1fr_1fr_1fr]" : "md:grid-cols-4"}`}
          >
            <Search q={kept.q} onSearch={(q) => set({ q })} />
            <Vendors value={params.get("vendor") ?? ""} onChange={(vendor) => set({ vendor })} />
            {tab === "invoice" ? (
              <>
                <Select
                  label="Who acts next"
                  none="Everyone"
                  options={ACTS}
                  value={acts}
                  onChange={(value) => set({ acts: value, step: "" })}
                />
                <Select
                  label="Problem"
                  none="All problems"
                  options={
                    problems.length > 1 ? { ...STOPS, [SEVERAL]: "Several, less frequent" } : STOPS
                  }
                  value={problems.length > 1 ? SEVERAL : problems[0]}
                  onChange={(problem) => set({ problem })}
                />
              </>
            ) : (
              <Select
                label="State"
                none="All states"
                options={LABELS_OF_STATUS}
                value={kept.status ?? undefined}
                onChange={(status) => set({ status })}
              />
            )}
            <Select
              label="Sort by"
              options={SORT}
              value={sort}
              onChange={(value) => set({ sort: value === "newest" ? "" : value })}
            />
          </div>
          {tab === "invoice" && acts && counts.data && (
            <Steps
              steps={counts.data.steps.filter((each) => each.acts === acts)}
              chosen={step}
              onChoose={(value) => set({ acts, step: value })}
            />
          )}
          {labels.length > 0 && (
            <ul className="mt-3 flex flex-wrap gap-2">
              {labels.map(([names, label]) => (
                <li key={label}>
                  <Button look="small" onClick={() => set(nothing([names].flat()))}>
                    {label}
                    <span aria-hidden="true" className="ml-2">
                      ×
                    </span>
                    <span className="sr-only">, remove this filter</span>
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <Loaded query={query}>
            {({ items, next_cursor, total }) => (
              <div className={query.isPlaceholderData ? "opacity-60" : ""}>
                {items.length > 0 ? (
                  <div className="mt-2">
                    <Rows tab={tab} items={items} />
                  </div>
                ) : isFiltered ? (
                  <Empty message="No document matches this search and these filters." />
                ) : (
                  <Empty
                    message={`No ${TABS[tab].many} yet.${canWork(me) ? " Upload the first ones to start." : ""}`}
                  />
                )}
                <div className="-mx-5 -mb-2 flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 pt-3.5">
                  <p className={NOTE}>
                    {step && onlyTheStep
                      ? `${total} ${total === 1 ? `invoice ${STEP[step].one}` : `invoices ${STEP[step].many}`}`
                      : isNarrower && ofType(tab) !== undefined
                        ? `${total} of ${ofType(tab)} ${TABS[tab].many}`
                        : `${total} ${total === 1 ? TABS[tab].one : TABS[tab].many}`}
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {cursor && (
                      <Button onClick={() => turnTo(earlier.at(-1) ?? "", earlier.slice(0, -1))}>
                        Previous
                      </Button>
                    )}
                    {next_cursor && (
                      <Button onClick={() => turnTo(next_cursor, [...earlier, cursor])}>Next</Button>
                    )}
                    {isFiltered && <Button onClick={() => set(nothing(FILTERS))}>Clear filters</Button>}
                  </div>
                </div>
              </div>
            )}
          </Loaded>
        </div>
      </section>
    </Page>
  );
}

function Search({ q, onSearch }: { q?: string; onSearch: (q: string) => void }) {
  const id = useId();
  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSearch((new FormData(event.currentTarget).get("q") as string).trim());
  }
  return (
    // The key empties the box when the search is cleared, or changed with Back.
    <form key={q} onSubmit={search} role="search" className="max-md:col-span-2">
      <label htmlFor={id} className="text-note font-semibold">Search</label>
      <div className="relative">
        <input
          id={id}
          name="q"
          type="search"
          maxLength={100}
          defaultValue={q}
          placeholder="Number or vendor"
          className={`${INPUT} pr-11`}
        />
        <button
          type="submit"
          aria-label="Search"
          className="absolute top-0 right-0 flex size-11 items-center justify-center rounded-control text-mut hover:text-ink"
        >
          <Icon name="search" />
        </button>
      </div>
    </form>
  );
}

function Vendors({ value, onChange }: { value?: string; onChange: (id: string) => void }) {
  const items = useVendorOptions().data?.items ?? [];
  const options: [string, string][] = items.map(({ id, name }) => [id, name ?? "Name not read"]);
  if (value && value !== "none" && !items.some(({ id }) => id === value)) {
    options.push([value, "Another vendor"]); // from an old link, or the names aren't here yet
  }
  options.push(["none", "Vendor not known"]);
  return (
    <Select label="Vendor" none="All vendors" options={options} value={value} onChange={onChange} />
  );
}

function Select(props: {
  label: string;
  none?: string;
  options: Record<string, string> | [string, string][];
  value?: string;
  onChange: (value: string) => void;
}) {
  const id = useId();
  const options = Array.isArray(props.options) ? props.options : Object.entries(props.options);
  return (
    <div className="min-w-0">
      <label htmlFor={id} className="text-note font-semibold">{props.label}</label>
      <select
        id={id}
        value={props.value ?? ""}
        onChange={(event) => props.onChange(event.target.value)}
        className={INPUT}
      >
        {props.none && <option value="">{props.none}</option>}
        {options.map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    </div>
  );
}

/** The steps of the person who acts next, each with its number. */
function Steps(props: {
  steps: Schemas["StepCount"][];
  chosen?: Schemas["Step"];
  onChoose: (step: string) => void;
}) {
  const all = props.steps.reduce((sum, { count }) => sum + count, 0);
  const one = (step: string, label: string, count: number) => {
    const isChosen = step === (props.chosen ?? "");
    return (
      <button
        key={step}
        type="button"
        aria-pressed={isChosen}
        onClick={() => props.onChoose(step)}
        className={`min-h-11 rounded-full border px-4 text-note font-semibold ${isChosen ? "border-sel bg-sel text-selink" : "border-line text-nav hover:bg-hov"}`}
      >
        {label} <span className="ml-1">{count}</span>
      </button>
    );
  };
  return (
    <div role="group" aria-label="Next step" className="mt-3.5 flex flex-wrap gap-2">
      {one("", "All", all)}
      {props.steps.map(({ step, count }) => one(step, STEP[step].label, count))}
    </div>
  );
}

// ---- The rows ----

const UPLOADED: Column = { label: "Uploaded", width: "11%" };
const COLUMNS: Record<Tab, Column[]> = {
  all: [{ label: "Number", width: "19%" }, { label: "Vendor", width: "33%" }, "Type", "State", UPLOADED],
  invoice: [
    { label: "Invoice", width: "14%" },
    { label: "Vendor", width: "27%" },
    "Order",
    { label: "Amount", number: true },
    { label: "Result", width: "23%" },
    UPLOADED,
  ],
  purchase_order: [
    { label: "Purchase order", width: "19%" },
    { label: "Vendor", width: "33%" },
    { label: "Amount", number: true },
    "State",
    UPLOADED,
  ],
  goods_receipt: [
    { label: "Goods receipt", width: "19%" },
    { label: "Vendor", width: "33%" },
    "Order",
    "State",
    UPLOADED,
  ],
  credit_note: [{ label: "Credit note", width: "19%" }, { label: "Vendor", width: "40%" }, "State", UPLOADED],
};

/** A very long number is cut off with dots, so that it never makes the page wider. */
const ONE_LINE = "inline-block max-w-56 truncate align-bottom whitespace-nowrap";

function Rows({ tab, items }: { tab: Tab; items: Item[] }) {
  const hasAmount = tab === "invoice" || tab === "purchase_order";
  const hasOrder = tab === "invoice" || tab === "goods_receipt";
  return (
    <Table label={TABS[tab].long} columns={COLUMNS[tab]}>
      {items.map((item) => (
        <Row key={item.id} isLink>
          <Td phone="start">
            {/* The link covers the whole row. */}
            <Link to={pageOf(item)} className={`font-semibold break-words after:absolute after:inset-0 ${LINK}`}>
              {item.document_number ?? item.file_name}
            </Link>
          </Td>
          <Td phone="below">
            <div className="flex items-start gap-2.5">
              {item.vendor && (
                <span
                  aria-hidden="true"
                  className="-my-1 flex size-8 shrink-0 items-center justify-center rounded-lg bg-soft text-label font-semibold text-nav max-xl:hidden"
                >
                  {initials(item.vendor)}
                </span>
              )}
              {/* On a phone, one line says what stands in two columns here. */}
              <span>
                {tab === "all" && <span className="md:hidden">{TYPE[item.doc_type]}, </span>}
                {item.vendor ?? "Vendor not known"}
                {hasOrder && item.order_number && (
                  <span className="md:hidden">
                    , <span className={ONE_LINE}>{item.order_number}</span>
                  </span>
                )}
              </span>
            </div>
          </Td>
          {tab === "all" && <Td phone="hidden">{TYPE[item.doc_type]}</Td>}
          {hasOrder && (
            <Td phone="hidden">
              <span className={ONE_LINE}>{item.order_number ?? "—"}</span>
            </Td>
          )}
          {hasAmount && <Td phone="end">{item.total ? money(item.total, item.currency) : "—"}</Td>}
          <Td phone={hasAmount && tab !== "invoice" ? "last" : "whole"}>
            <State item={item} />
          </Td>
          <Td phone={tab === "invoice" ? "hidden" : hasAmount ? "lastEnd" : "end"}>
            {shortDay(item.created_at)}
          </Td>
        </Row>
      ))}
    </Table>
  );
}

/** A person's decision, or else the result, or else how far reading is. And what stops it. */
function State({ item }: { item: Item }): ReactNode {
  let badge = STATUS[item.status];
  let note = item.problem && STOPS[item.problem];
  if (item.type_mismatch) {
    badge = { label: "Which type is it?", tone: "amber" };
    note = null;
  } else if (item.decision) {
    badge = DECISION[item.decision];
    if (item.outcome && isFinal(item.decision)) note = outcomeWords(item.outcome, item.decision).label;
  } else if (item.outcome && item.status !== "failed") {
    badge = OUTCOME[item.outcome];
  }
  return (
    <div className="max-md:flex max-md:flex-wrap max-md:items-center max-md:gap-x-2">
      <Badge {...badge} />
      {note && <p className="mt-0.5 text-note text-mut">{note}</p>}
    </div>
  );
}
