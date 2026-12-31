import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { DecisionCard } from "../components/DecisionCard";
import { DocumentNotices } from "../components/DocumentNotices";
import { Explanation } from "../components/Explanation";
import { History } from "../components/History";
import { InvoiceTop, isUnbuilt, sentenceOf } from "../components/InvoiceTop";
import { Lines } from "../components/Lines";
import { NextInvoice } from "../components/NextInvoice";
import { Empty, Loaded } from "../components/states";
import { SyncCard } from "../components/SyncCard";
import { Badge, ButtonLink, Card, LINK, Notice, NOTE, Page, ROWS } from "../components/ui";
import { VendorCard } from "../components/VendorCard";
import { VendorEmail } from "../components/VendorEmail";
import { useDocument, useResult, type Document } from "../documents";
import { useEmails } from "../emails";
import { moment, money, quantity } from "../format";
import { useTitle } from "../look";
import { LINE_OUTCOME, ruleWords, WAITED_FOR } from "../words";

type Schemas = components["schemas"];
type Run = Schemas["RunOut"];

const titleOf = (document: Document) => `Invoice ${document.document_number ?? document.file_name}`;

/** The start of a question. The person writes the rest. */
const aboutThis = ({ document_number, vendor_name }: Document) =>
  `Invoice ${document_number}${vendor_name ? ` from ${vendor_name}` : ""}: `;

export function ResultPage({ id, me }: { id: string; me: Me }) {
  const query = useDocument(id);
  useTitle(query.data ? titleOf(query.data) : "Invoice");
  return (
    <Loaded query={query}>
      {(document) => (
        <Page
          above={
            <>
              <Link to="/documents" className={LINK}>
                Documents
              </Link>{" "}
              / Invoice
            </>
          }
          title={titleOf(document)}
          actions={
            <>
              {document.doc_type === "invoice" && document.document_number && (
                <ButtonLink to="/ask" state={{ question: aboutThis(document) }}>
                  Ask about this invoice
                </ButtonLink>
              )}
              <ButtonLink to={`/documents/${id}`}>See the document</ButtonLink>
            </>
          }
        >
          {document.doc_type === "invoice" ? (
            <>
              <DocumentNotices document={document} me={me} />
              <Compared document={document} me={me} />
            </>
          ) : (
            <Empty message="Only an invoice has a result." />
          )}
        </Page>
      )}
    </Loaded>
  );
}

function Compared({ document, me }: { document: Document; me: Me }) {
  const query = useResult(document);
  // The step this invoice had when this person decided, and how many decisions there were.
  const [sent, setSent] = useState<{ step: Schemas["Step"]; before: number } | null>(null);
  return (
    <Loaded query={query}>
      {(result) =>
        result.run ? (
          <WithResult
            document={document}
            me={me}
            result={result}
            run={result.run}
            // Only the newest result can be decided, so wait while it is loading. Not while the
            // page asks every few seconds about the tracker: the button would flicker.
            loading={query.isFetching && result.sync?.status !== "queued"}
            saved={sent && result.decisions.length > sent.before ? sent.step : null}
            onSend={() =>
              setSent({ step: result.next_step.step, before: result.decisions.length })
            }
          />
        ) : (
          <>
            <InvoiceTop document={document} result={result} emails={{ isPending: false }} />
            <Columns
              left={<History document={document} />}
              right={document.fields.length > 0 && <VendorCard document={document} me={me} />}
            />
          </>
        )
      }
    </Loaded>
  );
}

function Columns({ left, right }: { left: ReactNode; right: ReactNode }) {
  return (
    <div className="grid items-start gap-5.5 xl:grid-cols-[minmax(0,2.1fr)_minmax(0,1fr)]">
      <div className="min-w-0 space-y-5.5">{left}</div>
      <div className="min-w-0 space-y-5.5">{right}</div>
    </div>
  );
}

function WithResult(props: {
  document: Document;
  me: Me;
  result: Schemas["ResultOut"];
  run: Run;
  loading: boolean;
  saved: Schemas["Step"] | null;
  onSend: () => void;
}) {
  const { document, me, result, run, saved } = props;
  const emails = useEmails(document, run.id);
  return (
    <>
      <InvoiceTop document={document} result={result} emails={emails} />
      <Columns
        left={
          <>
            <Lines run={run} />
            <Reasons run={run} case_={result.case} />
            {run.reasons.length > 0 && <Explanation document={document} run_id={run.id} me={me} />}
            <VendorEmail document={document} run_id={run.id} me={me} query={emails} />
            <Checks run={run} />
            <History document={document} />
          </>
        }
        right={
          <>
            <DecisionCard {...props}>
              {saved && <NextInvoice id={document.id} step={saved} result={result} />}
            </DecisionCard>
            {result.sync && <SyncCard sync={result.sync} id={document.id} me={me} />}
            <VendorCard document={document} me={me} />
          </>
        }
      />
    </>
  );
}

function Reasons({ run, case_ }: { run: Run; case_: Schemas["CaseOut"] | null }) {
  const unbuilt = run.reasons.find(isUnbuilt);
  const reasons = run.reasons.filter((reason) => reason !== unbuilt);
  const waitingSince = case_?.waiting_for_supplier_since;
  const closed = case_?.closed_because ?? [];
  return (
    <Card title="The reasons">
      <div className="space-y-3">
        {waitingSince && (
          <Notice tone="blue">
            <p className="font-medium">Waiting for the supplier since {moment(waitingSince)}</p>
          </Notice>
        )}
        {reasons.some((reason) => reason.code === "awaiting_receipt") && (
          <Notice tone="amber">
            <p className="font-medium">Waiting for goods receipt</p>
            <p>The invoice is checked again when the receipt arrives.</p>
          </Notice>
        )}
        <ul className={ROWS}>
          {reasons.map((reason, n) => (
            <li key={n} className="flex flex-col items-start gap-1 py-2.5 md:flex-row md:gap-3">
              <span className="shrink-0">
                <Badge {...LINE_OUTCOME[reason.outcome]} />
              </span>
              <span className="min-w-0 break-words">
                {sentenceOf(reason)}
                {reason.other_invoice && (
                  <>
                    {" "}
                    <Link to={`/documents/${reason.other_invoice.document_id}`} className={LINK}>
                      See invoice {reason.other_invoice.number ?? "without a number"}
                    </Link>
                  </>
                )}
              </span>
            </li>
          ))}
        </ul>
        {reasons.length === 0 && <p>No problem was found.</p>}
        {closed.length > 0 && (
          <p>
            Its case closed by itself, because it was open only for this:{" "}
            {closed.map((code) => WAITED_FOR[code] ?? "another check").join(", ")}. Nobody has
            cleared it yet.
          </p>
        )}
        {unbuilt && <p className={NOTE}>{unbuilt.sentence}</p>}
      </div>
    </Card>
  );
}

function Checks({ run }: { run: Run }) {
  const { price_pct, price_abs, qty_tol } = run.limits;
  return (
    <Card title="How it was checked">
      <p>
        Policy version {run.policy_version}, on {moment(run.created_at)}.
      </p>
      {price_pct !== undefined && price_abs !== undefined && qty_tol !== undefined && (
        <p>
          Allowed difference: price within both {quantity(price_pct)}% and{" "}
          {money(price_abs, "INR")} a unit, quantity up to {quantity(qty_tol)}.
        </p>
      )}
      {run.not_checked.length > 0 && (
        <p className="mt-2">
          Not checked yet: {run.not_checked.map(ruleWords).join(", ")}
        </p>
      )}
    </Card>
  );
}

