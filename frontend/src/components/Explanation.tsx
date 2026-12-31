/** The AI's explanation of a result, with its evidence. It decides nothing, and the rest of the page
 * never waits for it. */
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { canWork, useExplain, useInvestigation, type Document } from "../documents";
import { moment } from "../format";
import {
  ACTION,
  EXPLANATION_FAILURE,
  fieldWords,
  LEFT_OUT,
  sectionId,
} from "../words";
import { sentenceOf } from "./InvoiceTop";
import { ErrorText } from "./states";
import { Badge, Button, Card, LINK, NOTE, Notice } from "./ui";

type Schemas = components["schemas"];
type Investigation = Schemas["InvestigationOut"];
type Pack = Schemas["Pack"];
type Claim = Schemas["Claim"];
type Value = Schemas["Value"];

export function Explanation({ document, run_id, me }: { document: Document; run_id: string; me: Me }) {
  const query = useInvestigation(document, run_id);
  const explain = useExplain(document.id);
  const found = query.data ?? null;
  const isOld = found !== null && (found.out_of_date || found.run_id !== run_id);
  const isWorking = !isOld && found?.state === "waiting";
  const button = (label: string) =>
    canWork(me) && (
      <Button disabled={explain.isPending} onClick={explain.send}>
        {label}
      </Button>
    );
  return (
    <Card
      title="Explanation"
      aside={
        found?.answer && !isOld && <span className={NOTE}>Written by AI, checked by code</span>
      }
    >
      <div className="space-y-4">
        {/* Always there, so that a screen reader hears it change. */}
        <p role="status" className={isWorking ? "" : "sr-only"}>
          {isWorking
            ? "Mizan is writing the explanation. You can go on working, and decide, while it does."
            : found && !isOld && "The explanation has ended."}
        </p>
        {query.isPending && <p>Loading…</p>}
        {query.error && !query.data && (
          <p className="text-redink">
            <ErrorText error={query.error} />
          </p>
        )}
        {query.data === null && (
          <>
            {canWork(me) ? (
              <p>AI can explain what is wrong, with the evidence. It never decides.</p>
            ) : (
              <p>Nobody has asked for an explanation.</p>
            )}
            {button("Explain this result")}
          </>
        )}
        {found && isOld && (
          <>
            <Notice tone="amber">
              <p className="font-medium">Out of date</p>
              <p>There is a newer result. This explanation isn't about it.</p>
            </Notice>
            {button("Explain this result")}
            {found.evidence && (
              <details>
                <summary className="cursor-pointer font-medium">Show the old explanation</summary>
                <div className="mt-3">
                  <Explained found={found} evidence={found.evidence} />
                </div>
              </details>
            )}
          </>
        )}
        {found && !isOld && !isWorking && (
          <>
            <Ended found={found} />
            {found.state !== "done" && button("Retry")}
            {found.evidence && <Explained found={found} evidence={found.evidence} />}
          </>
        )}
        {explain.error && (
          <p role="alert" className="text-redink">
            <ErrorText error={explain.error} />
          </p>
        )}
      </div>
    </Card>
  );
}

/** Why there is no explanation, if there is none. */
function Ended({ found }: { found: Investigation }) {
  if (found.state === "failed") {
    return (
      <Notice tone="amber">
        <p className="font-medium">AI explanation unavailable</p>
        <p>
          {EXPLANATION_FAILURE[found.error ?? "internal_error"]} The result of the rules stands, and
          you can decide without it.
        </p>
      </Notice>
    );
  }
  if (found.state === "insufficient_evidence") {
    return (
      <Notice tone="amber">
        <p className="font-medium">Not enough evidence to explain this</p>
        <p>So the AI wasn't asked. What is missing stands below.</p>
      </Notice>
    );
  }
  if (found.state === "unusable") {
    return (
      <Notice tone="amber">
        <p className="font-medium">The AI gave no usable explanation</p>
        <p>None of its facts passed the check against the evidence.</p>
      </Notice>
    );
  }
  return null;
}

function Explained({ found, evidence }: { found: Investigation; evidence: Pack }) {
  const { answer } = found;
  const claims = (items: Claim[]) => <Claims items={items} evidence={evidence} />;
  const missing = [...evidence.missing.map(({ text }) => text), ...(answer?.unknowns ?? [])];
  return (
    <div className="space-y-4">
      {answer && (
        <p className="text-note text-mut">
          Written by AI from the evidence below. Check it before you decide.
        </p>
      )}
      {evidence.keyword_only && (
        <Notice tone="amber">
          <p className="font-medium">Keyword search only</p>
          <p>The policies weren't searched by meaning, so a section that matters may be missing.</p>
        </Notice>
      )}
      <Part title="What the rules found">
        <ol className="space-y-1">
          {evidence.reasons.map((reason, n) => (
            <li key={reason.id} id={`reason-${reason.id}`} className="scroll-mt-4 break-words">
              <span className="font-medium">Reason {n + 1}:</span> {sentenceOf(reason)}
            </li>
          ))}
        </ol>
      </Part>
      {answer && answer.facts.length > 0 && <Part title="Facts">{claims(answer.facts)}</Part>}
      {answer && answer.conflicts.length > 0 && (
        <Part title="Where the evidence disagrees">{claims(answer.conflicts)}</Part>
      )}
      {answer && answer.interpretation.length > 0 && (
        <Part title="What it may mean">
          <Badge label="The AI's reading" tone="blue" />
          {claims(answer.interpretation)}
        </Part>
      )}
      {missing.length > 0 && (
        <Part title="Still missing">
          <ul className="list-disc space-y-1 pl-5">
            {missing.map((text) => (
              <li key={text} className="break-words">
                {text}
              </li>
            ))}
          </ul>
        </Part>
      )}
      {answer && answer.actions.length > 0 && (
        <Part title="Possible next steps">
          <ul className="list-disc space-y-1 pl-5">
            {answer.actions.map((action) => (
              <li key={action}>{ACTION[action]}</li>
            ))}
          </ul>
        </Part>
      )}
      <Evidence evidence={evidence} />
      {answer && answer.left_out.length > 0 && <LeftOut claims={answer.left_out} />}
      {found.finished_at && (
        <p className="text-note text-mut">
          Asked by {found.asked_by ?? "another program"}. {moment(found.finished_at)}
        </p>
      )}
    </div>
  );
}

function Part({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="font-semibold">{title}</h3>
      {children}
    </section>
  );
}

function Claims({ items, evidence }: { items: Claim[]; evidence: Pack }) {
  return (
    <ul className="space-y-2">
      {items.map(({ text, ids }) => (
        <li key={text} className="break-words">
          <p>{text}</p>
          <Sources ids={ids} evidence={evidence} />
        </li>
      ))}
    </ul>
  );
}

const placeOf = ({ number, page }: Value) =>
  `${number ?? "Without a number"}${page === null ? "" : `, page ${page}`}`;

const linkTo = ({ document_id, page }: Value) =>
  `/documents/${document_id}${page === null ? "" : `?page=${page}`}`;

const sectionName = ({ title, version, heading }: Schemas["PolicyText"]) => {
  const number = /^\d+/.exec(heading)?.[0];
  return `${title} v${version}, ${number ? `section ${number}` : heading}`;
};

function Sources({ ids, evidence }: { ids: string[]; evidence: Pack }) {
  const { pathname } = useLocation();
  const links = new Map<string, string>(); // two values of the same page need only one link
  for (const id of ids) {
    const reason = evidence.reasons.findIndex((each) => each.id === id);
    const value = evidence.values.find((each) => each.id === id);
    const policy = evidence.policies.find((each) => each.id === id);
    if (reason >= 0) links.set(`Reason ${reason + 1}`, `${pathname}#reason-${id}`);
    if (value) {
      const changed = value.changed_by_person ? " (changed by a person)" : "";
      links.set(placeOf(value) + changed, linkTo(value));
    }
    if (policy) {
      links.set(sectionName(policy), `/policies/${policy.policy_id}#${sectionId(policy.heading)}`);
    }
  }
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-note">
      {[...links].map(([name, to]) =>
        to.startsWith(`${pathname}#`) ? (
          // On this page: the browser itself goes there.
          <a key={name} href={to} className={LINK}>
            {name}
          </a>
        ) : (
          <Link key={name} to={to} className={LINK}>
            {name}
          </Link>
        ),
      )}
    </p>
  );
}

/** Every value that the AI got, exactly as printed. */
function Evidence({ evidence }: { evidence: Pack }) {
  if (evidence.values.length + evidence.policies.length === 0) return null;
  return (
    <details>
      <summary className="cursor-pointer font-medium">
        The evidence ({evidence.values.length + evidence.policies.length})
      </summary>
      <ul className="mt-2 space-y-1 text-note">
        {evidence.values.map((value) => (
          <li key={value.id} className="break-words">
            <Link to={linkTo(value)} className={LINK}>
              {placeOf(value)}
            </Link>
            {value.line !== null &&
              `, ${value.line_kind === "charge" ? "charge" : "row"} ${value.line}`}
            , {fieldWords(value.name).label}: {value.text ?? "nothing was read"}
            {value.changed_by_person
              ? `. Changed by a person${value.value === null ? ": not printed" : ` to ${value.value}`}`
              : !value.is_certain && ". Not certain"}
          </li>
        ))}
        {evidence.policies.map((policy) => (
          <li key={policy.id} className="break-words">
            <Link to={`/policies/${policy.policy_id}#${sectionId(policy.heading)}`} className={LINK}>
              {sectionName(policy)}
            </Link>
            {policy.for_vendor && " (agreement with this vendor)"}
          </li>
        ))}
      </ul>
    </details>
  );
}

function LeftOut({ claims }: { claims: Schemas["LeftOut"][] }) {
  return (
    <details>
      <summary className="cursor-pointer font-medium">
        Left out: not supported by the evidence ({claims.length})
      </summary>
      <ul className="mt-2 space-y-2 text-note">
        {claims.map(({ text, because }, n) => (
          <li key={n} className="break-words">
            <p className="text-mut">{text}</p>
            {because.map(({ code, detail }) => (
              <p key={`${code} ${detail}`}>
                {LEFT_OUT[code]}
                {detail && `: ${detail}`}
              </p>
            ))}
          </li>
        ))}
      </ul>
    </details>
  );
}
