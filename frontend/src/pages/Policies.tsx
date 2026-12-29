/** The customer's policies, and the search in them. The search finds sections. It never answers. */
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";
import { ErrorText, Empty, Loaded } from "../components/states";
import { Badge, Button, Card, INPUT, LINK, Notice, Page, Table, Td, Th } from "../components/ui";
import { day } from "../format";
import {
  usePolicies,
  usePolicy,
  useSearchPolicies,
  type Found,
  type Policy,
  type Search,
} from "../policies";
import { FOUND_BY, POLICY_STATE, sectionId } from "../words";

const validity = ({ valid_from, valid_to }: Policy) =>
  valid_to ? `${day(valid_from)} to ${day(valid_to)}` : `From ${day(valid_from)}`;
const nameOf = (vendor: { name: string | null }) => vendor.name ?? "Name not readable";

export function Policies() {
  const query = usePolicies();
  return (
    <Page title="Policies">
      <Loaded query={query}>
        {({ items }) =>
          items.length ? (
            <>
              <SearchCard policies={items} />
              <Card title="Documents">
                <Documents policies={items} />
              </Card>
            </>
          ) : (
            <Card>
              <Empty message="No policies have been loaded yet." />
            </Card>
          )
        }
      </Loaded>
    </Page>
  );
}

function Documents({ policies }: { policies: Policy[] }) {
  return (
    <Table
      label="Policies"
      head={
        <>
          <Th>Document</Th>
          <Th number>Version</Th>
          <Th>Valid</Th>
          <Th>Today</Th>
          <Th>For</Th>
        </>
      }
    >
      {policies.map((policy) => (
        <tr key={policy.id}>
          <Td>
            <Link to={`/policies/${policy.id}`} className={LINK}>
              {policy.title}
            </Link>
          </Td>
          <Td number>{policy.version}</Td>
          <Td>{validity(policy)}</Td>
          <Td>
            <Badge {...POLICY_STATE[policy.state]} />
          </Td>
          <Td>{policy.vendor ? nameOf(policy.vendor) : "Every vendor"}</Td>
        </tr>
      ))}
    </Table>
  );
}

// ---- Search ----

function SearchCard({ policies }: { policies: Policy[] }) {
  const search = useSearchPolicies();
  const [question, setQuestion] = useState("");
  const [vendor, setVendor] = useState("");
  const [date, setDate] = useState("");
  // Any other vendor has no documents of its own, so choosing it would change nothing.
  const vendors = new Map(policies.flatMap(({ vendor: v }) => (v ? [[v.id, nameOf(v)]] : [])));
  return (
    <Card title="Search">
      <form
        className="grid gap-3 md:grid-cols-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (!question.trim()) return;
          const body: Search = { question: question.trim() };
          if (vendor) body.vendor_id = vendor;
          if (date) body.checked_on = date;
          search.mutate(body);
        }}
      >
        <label className="block md:col-span-2">
          Question
          <input
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            maxLength={1000}
            required
            className={INPUT}
          />
          <span className="text-sm text-slate-600">
            It is sent to Google's AI, so don't type personal data.
          </span>
        </label>
        <label className="block">
          Vendor
          <select
            value={vendor}
            onChange={(event) => setVendor(event.target.value)}
            className={INPUT}
          >
            <option value="">Only what is for every vendor</option>
            {[...vendors].map(([id, name]) => (
              <option key={id} value={id}>
                {name}
              </option>
            ))}
          </select>
          <span className="text-sm text-slate-600">
            Only vendors with a document of their own are listed.
          </span>
        </label>
        <label className="block">
          Checked on
          <input
            type="date"
            value={date}
            onChange={(event) => setDate(event.target.value)}
            className={INPUT}
          />
          <span className="text-sm text-slate-600">
            The day Mizan checked the invoice, not the date printed on it. Empty: today.
          </span>
        </label>
        <div>
          <Button type="submit" look="main" disabled={search.isPending}>
            {search.isPending ? "Searching…" : "Search"}
          </Button>
        </div>
      </form>
      {search.error && (
        <p role="alert" className="mt-4 text-red-800">
          <ErrorText error={search.error} />
        </p>
      )}
      {search.data && search.variables && (
        <div className="mt-4 space-y-3">
          <p role="status">
            {search.data.sections.length === 0
              ? "Nothing suitable found"
              : `Sections found: ${search.data.sections.length}`}{" "}
            for “{search.variables.question}”, as valid on {day(search.data.checked_on)}
            {search.variables.vendor_id && `, for ${vendors.get(search.variables.vendor_id)}`}.
          </p>
          {search.data.keyword_only && (
            <Notice tone="amber">
              <p className="font-medium">Keyword search only</p>
              <p>
                The search by meaning isn't available at the moment. Sections that say the same in
                other words may be missing.
              </p>
            </Notice>
          )}
          <ol className="space-y-3">
            {search.data.sections.map((found) => (
              <Result key={`${found.policy_id} ${found.page} ${found.heading}`} found={found} />
            ))}
          </ol>
        </div>
      )}
    </Card>
  );
}

function Result({ found }: { found: Found }) {
  return (
    <li className="space-y-2 rounded-md border border-slate-200 p-3">
      <p className="flex flex-wrap items-center justify-between gap-2">
        <span className="min-w-0 font-medium break-words">{found.heading}</span>
        <Badge {...FOUND_BY[found.found_by]} />
      </p>
      <p className="text-sm text-slate-600">
        <Link to={`/policies/${found.policy_id}`} className={LINK}>
          {found.title}
        </Link>
        , version {found.version}, page {found.page}
        {found.vendor && `, only for ${nameOf(found.vendor)}`}
      </p>
      <p className="break-words whitespace-pre-line">{found.text}</p>
    </li>
  );
}

// ---- One document ----

export function PolicyPage({ id }: { id: string }) {
  const query = usePolicy(id);
  const place = useLocation().hash.slice(1);
  const isLoaded = query.data !== undefined;
  useEffect(() => {
    if (isLoaded && place) document.getElementById(place)?.scrollIntoView();
  }, [isLoaded, place]);
  return (
    <Page title={query.data?.title ?? "Policy"}>
      <p>
        <Link to="/policies" className={LINK}>
          All policies
        </Link>
      </p>
      <Loaded query={query}>
        {(policy) => (
          <>
            <Card>
              <p className="flex flex-wrap items-center gap-2">
                <Badge {...POLICY_STATE[policy.state]} />
                Version {policy.version}. {validity(policy)}.{" "}
                {policy.vendor ? `Only for ${nameOf(policy.vendor)}.` : "For every vendor."}
              </p>
              {!policy.found_by_meaning && (
                <p className="mt-2">Until this document is prepared, searches are by keyword only.</p>
              )}
            </Card>
            {policy.sections.map((section, n) => (
              <Card
                key={`${section.page} ${section.heading}`}
                // A section that goes on over the page stands here twice. A link goes to its start.
                id={
                  policy.sections[n - 1]?.heading === section.heading
                    ? undefined
                    : sectionId(section.heading)
                }
                title={section.heading}
              >
                <p className="break-words whitespace-pre-line">{section.text}</p>
                <p className="mt-2 text-sm text-slate-600">Page {section.page}</p>
              </Card>
            ))}
          </>
        )}
      </Loaded>
    </Page>
  );
}
