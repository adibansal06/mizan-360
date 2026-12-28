import { useId, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useSearchParams } from "react-router";
import type { Me } from "../auth";
import { Empty, Loaded } from "../components/states";
import { Badge, Button, ButtonLink, Card, INPUT, LINK, Page, Table, Td, Th } from "../components/ui";
import { canWork, useDocuments, type Filters } from "../documents";
import { moment } from "../format";
import { DECISION, OUTCOME, outcomeWords, READABLE, STATUS, TYPE } from "../words";

type Status = keyof typeof STATUS;
const STATUSES = Object.keys(STATUS) as Status[];
const OUTCOMES = Object.keys(OUTCOME) as (keyof typeof OUTCOME)[];

/** The search, the filters and the page are in the address, so Back and a shared link work. */
export function Documents({ me }: { me: Me }) {
  const [params, setParams] = useSearchParams();
  const state = useLocation().state as { earlier?: string[] } | null;
  const earlier = state?.earlier ?? []; // the cursors of the pages before this one
  const cursor = params.get("cursor") ?? "";
  const filters: Filters = {
    q: params.get("q") || undefined,
    doc_type: READABLE.find((type) => type === params.get("type")),
    status: STATUSES.find((status) => status === params.get("status")),
    outcome: OUTCOMES.find((outcome) => outcome === params.get("outcome")),
  };
  const query = useDocuments({ ...filters, cursor: cursor || undefined });
  const filtered = Object.values(filters).some(Boolean);

  function change(name: string, value: string) {
    const next = new URLSearchParams(params);
    next.delete("cursor"); // the results are different, so start on their first page
    if (value) next.set(name, value);
    else next.delete(name);
    setParams(next);
  }

  function turnTo(page: string, before: string[]) {
    const next = new URLSearchParams(params);
    if (page) next.set("cursor", page);
    else next.delete("cursor");
    setParams(next, { state: { earlier: before } });
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    change("q", (new FormData(event.currentTarget).get("q") as string).trim());
  }

  const upload = canWork(me) && (
    <ButtonLink look="main" to="/upload">
      Upload documents
    </ButtonLink>
  );
  return (
    <Page title="Documents" actions={upload}>
      <Card>
        <div className="mb-4 flex flex-wrap items-end gap-3">
          {/* The key empties the box when the search is cleared, or changed with Back. */}
          <form key={filters.q} onSubmit={search} className="flex grow items-end gap-2">
            <label className="grow">
              Search
              <input
                name="q"
                type="search"
                maxLength={100}
                defaultValue={filters.q}
                placeholder="Number or vendor"
                className={INPUT}
              />
            </label>
            <Button type="submit">Search</Button>
          </form>
          <Select label="Type" value={filters.doc_type} onChange={(value) => change("type", value)}>
            {READABLE.map((type) => (
              <option key={type} value={type}>
                {TYPE[type]}
              </option>
            ))}
          </Select>
          <Select label="Status" value={filters.status} onChange={(value) => change("status", value)}>
            {STATUSES.map((status) => (
              <option key={status} value={status}>
                {STATUS[status].label}
              </option>
            ))}
          </Select>
          <Select
            label="Result"
            value={filters.outcome}
            onChange={(value) => change("outcome", value)}
          >
            {OUTCOMES.map((outcome) => (
              <option key={outcome} value={outcome}>
                {OUTCOME[outcome].label}
              </option>
            ))}
          </Select>
        </div>
        <Loaded query={query}>
          {({ items, next_cursor }) => (
            <div className={query.isPlaceholderData ? "opacity-60" : ""}>
              {items.length > 0 ? (
                <Rows items={items} />
              ) : filtered ? (
                <div className="text-center">
                  <Empty message="No document matches this search and these filters." />
                  <Button onClick={() => setParams({})}>Clear search and filters</Button>
                </div>
              ) : (
                <Empty
                  message={`No documents yet.${canWork(me) ? " Upload the first ones to start." : ""}`}
                />
              )}
              <div className="mt-4 flex justify-end gap-2">
                {cursor && (
                  <Button onClick={() => turnTo(earlier.at(-1) ?? "", earlier.slice(0, -1))}>
                    Previous
                  </Button>
                )}
                {next_cursor && (
                  <Button onClick={() => turnTo(next_cursor, [...earlier, cursor])}>Next</Button>
                )}
              </div>
            </div>
          )}
        </Loaded>
      </Card>
    </Page>
  );
}

function Select(props: {
  label: string;
  value?: string | null;
  onChange: (value: string) => void;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id}>{props.label}</label>
      <select
        id={id}
        value={props.value ?? ""}
        onChange={(event) => props.onChange(event.target.value)}
        className={INPUT}
      >
        <option value="">All</option>
        {props.children}
      </select>
    </div>
  );
}

type Item = NonNullable<ReturnType<typeof useDocuments>["data"]>["items"][number];

function Rows({ items }: { items: Item[] }) {
  const head = (
    <>
      <Th>Number</Th>
      <Th>Status</Th>
      <Th>Result</Th>
      <Th>Decision</Th>
      <Th>Type</Th>
      <Th>Vendor, as printed</Th>
      <Th>Uploaded</Th>
    </>
  );
  return (
    <Table label="Documents" head={head}>
      {items.map((item) => (
        <tr key={item.id} className="relative hover:bg-slate-50">
          <Td>
            {/* The link covers the whole row. */}
            <Link to={`/documents/${item.id}`} className={`${LINK} after:absolute after:inset-0`}>
              {item.document_number ?? item.file_name}
            </Link>
          </Td>
          <Td>
            <Badge {...STATUS[item.status]} />
            {item.type_mismatch && <Badge label="Which type is it?" tone="amber" />}
          </Td>
          <Td>{item.outcome ? <Badge {...outcomeWords(item.outcome, item.decision)} /> : "—"}</Td>
          <Td>{item.decision ? <Badge {...DECISION[item.decision]} /> : "—"}</Td>
          <Td>{TYPE[item.doc_type]}</Td>
          <Td>{item.vendor_name ?? "—"}</Td>
          <Td>{moment(item.created_at)}</Td>
        </tr>
      ))}
    </Table>
  );
}
