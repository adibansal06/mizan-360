import { useState } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { DocumentNotices } from "../components/DocumentNotices";
import { Explanation } from "../components/Explanation";
import { VendorEmail } from "../components/VendorEmail";
import { SyncCard } from "../components/SyncCard";
import { VendorCard } from "../components/VendorCard";
import { Empty, ErrorText, Loaded } from "../components/states";
import { Badge, Button, ButtonLink, Card, INPUT, LINK, Notice, Page, Row, Table, Td } from "../components/ui";
import { isBusy, useDecide, useDocument, useResult, type Document } from "../documents";
import { moment, money, quantity, shownAs } from "../format";
import { useTitle } from "../look";
import {
  DECISION,
  fieldWords,
  inSentence,
  isFinal,
  LINE_OUTCOME,
  MARK,
  outcomeWords,
  REASON_CODE,
  ruleWords,
  TYPE,
  WAITED_FOR,
} from "../words";

type Schemas = components["schemas"];
type Run = Schemas["RunOut"];
type Line = Schemas["LineResultOut"];
type ByPerson = Schemas["ByPersonOut"];
type Decided = Schemas["DecisionOut"];
type Decision = Schemas["Decision"];

const titleOf = (document: Document) => `Invoice ${document.document_number ?? document.file_name}`;

export function ResultPage({ id, me }: { id: string; me: Me }) {
  const query = useDocument(id);
  useTitle(query.data ? titleOf(query.data) : "Invoice");
  return (
    <Loaded query={query}>
      {(document) => (
        <Page
          title={titleOf(document)}
          actions={<ButtonLink to={`/documents/${id}`}>See the document</ButtonLink>}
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
  const vendor = document.fields.length > 0 && <VendorCard document={document} me={me} />;
  return (
    <Loaded query={query}>
      {(result) =>
        result.run ? (
          <>
            <Outcome
              run={result.run}
              closed={result.case?.closed_because ?? null}
              decision={result.decisions.find(({ decision }) => isFinal(decision))}
              waitingSince={result.case?.waiting_for_supplier_since ?? null}
            />
            {result.run.reasons.length > 0 && (
              <Explanation document={document} run_id={result.run.id} me={me} />
            )}
            <VendorEmail document={document} run_id={result.run.id} me={me} />
            {result.sync && <SyncCard sync={result.sync} id={document.id} me={me} />}
            {vendor}
            <Lines run={result.run} />
            <Checks run={result.run} />
            <ByPeople items={result.by_people} currency={result.run.currency} />
            <Decisions
              document={document}
              result={result}
              run={result.run}
              // Only the newest result can be decided, so wait while it is loading. Not while the
              // page asks every few seconds about the tracker: the buttons would flicker.
              loading={query.isFetching && result.sync?.status !== "queued"}
            />
          </>
        ) : (
          <>
            {!isBusy(document) && (
              <Card>
                <Empty message="This invoice has no result yet." />
              </Card>
            )}
            {vendor}
          </>
        )
      }
    </Loaded>
  );
}

function Outcome({
  run,
  closed,
  decision,
  waitingSince,
}: {
  run: Run;
  closed: string[] | null;
  decision: Decided | undefined;
  waitingSince: string | null;
}) {
  // Not a problem of this invoice, so it never stands in front of one.
  const unbuilt = run.reasons.find((reason) => reason.code === "checks_not_built");
  const reasons = run.reasons.filter((reason) => reason !== unbuilt);
  const waiting = reasons.some((reason) => reason.code === "awaiting_receipt");
  return (
    <Card title="Result">
      <p className="font-medium">
        This invoice: <Badge {...outcomeWords(run.outcome, decision?.decision)} />
      </p>
      {decision && (
        <div className="mt-3">
          <DecisionLine decision={decision} currency={run.currency} />
        </div>
      )}
      {waitingSince && (
        <div className="mt-3">
          <Notice tone="blue">
            <p className="font-medium">Waiting for the supplier since {moment(waitingSince)}</p>
          </Notice>
        </div>
      )}
      {waiting && (
        <div className="mt-3">
          <Notice tone="amber">
            <p className="font-medium">Waiting for goods receipt</p>
            <p>The invoice is checked again when the receipt arrives.</p>
          </Notice>
        </div>
      )}
      <ul className="mt-3 divide-y divide-line2">
        {reasons.map((reason, n) => (
          <li key={n} className="flex flex-col items-start gap-1 py-2 sm:flex-row sm:gap-3">
            <span className="shrink-0">
              <Badge {...LINE_OUTCOME[reason.outcome]} />
            </span>
            <span className="min-w-0 break-words">
              {reason.sentence}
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
      {reasons.length === 0 && <p className="mt-3">Everything that was checked agrees.</p>}
      {closed && closed.length > 0 && (
        <p className="mt-3">
          Its case closed by itself, because it was open only for this:{" "}
          {closed.map((code) => WAITED_FOR[code] ?? "another check").join(", ")}. Nobody has
          cleared it yet.
        </p>
      )}
      {unbuilt && <p className="mt-3 text-note text-mut">{unbuilt.sentence}</p>}
    </Card>
  );
}

/** It blocks nothing, but whoever decides should know that a person gave or changed these. */
function ByPeople({ items, currency }: { items: ByPerson[]; currency: string | null }) {
  if (items.length === 0) return null;
  return (
    <Card title="Look at these before you decide">
      <ul className="divide-y divide-line2">
        {items.map((item) => (
          <li
            key={[item.document_id, item.kind, item.line, item.name].join()}
            className="space-y-1 py-2 break-words"
          >
            <p>
              <Link to={`/documents/${item.document_id}`} className={LINK}>
                {TYPE[item.document_type]} {item.document_number ?? "without a number"}
              </Link>
              {item.line !== null && `, ${item.kind === "charge" ? "charge" : "row"} ${item.line}`},{" "}
              {inSentence(fieldWords(item.name).label)}: {whatHappened(item, currency)} by {item.by}.
              {item.reason && ` Reason: ${item.reason}`}
            </p>
            <p className="flex flex-wrap gap-2">
              {item.marks.map((mark) => (
                <Badge key={mark} {...MARK[mark]} />
              ))}
            </p>
          </li>
        ))}
      </ul>
    </Card>
  );
}

function whatHappened(item: ByPerson, currency: string | null) {
  const { name, raw_text, read_value, value } = item;
  const show = (value: string) => shownAs(name, { value, raw_text: null }, currency);
  const read =
    read_value !== null
      ? `read as ${show(read_value)}`
      : raw_text !== null
        ? `read as ${raw_text} (not certain)`
        : "nothing was read";
  if (value === null) return `${read}, marked as not printed`;
  if (!item.marks.includes("changed")) return `${read}, confirmed`;
  return `${read}, ${raw_text === null ? "given as" : "changed to"} ${show(value)}`;
}

const orDash = (text: string | null, show: (text: string) => string) =>
  text === null ? "—" : show(text);

function acceptedWords({ mode, accepted, ordered, receipts }: Line) {
  if (mode === "two_way") return "Not needed for a service";
  if (accepted !== null) {
    return quantity(accepted) + (ordered === null ? "" : ` of ${quantity(ordered)}`);
  }
  if (mode === null) return "—";
  return receipts.length > 0 ? "Not certain" : "No receipt yet";
}

function Lines({ run }: { run: Run }) {
  const price = (text: string) => money(text, run.currency);
  const number = (label: string) => ({ label, number: true });
  const columns = [
    "Item",
    ...["Ordered", "Accepted", "Invoiced", "Order price", "Invoice price"].map(number),
    "Result",
  ];
  return (
    <Card title="Line by line">
      {run.order && (
        <p className="mb-3">
          Compared with order{" "}
          <Link to={`/documents/${run.order.document_id}`} className={LINK}>
            {run.order.number ?? "without a number"}
          </Link>
        </p>
      )}
      <Table label="Line by line" columns={columns}>
        {run.lines.map((line) => (
          <Row key={line.line}>
            <Td>
              <p className="min-w-40">{line.description ?? line.item_code ?? `Line ${line.line}`}</p>
              <p className="text-note text-mut">
                {[line.item_code, line.unit].filter(Boolean).join(" · ")}
              </p>
              {line.receipts.map((receipt) => (
                <p key={receipt.document_id} className="text-note">
                  <Link to={`/documents/${receipt.document_id}`} className={LINK}>
                    Receipt {receipt.number ?? "without a number"}
                  </Link>
                </p>
              ))}
            </Td>
            <Td>{orDash(line.ordered, quantity)}</Td>
            <Td>{acceptedWords(line)}</Td>
            <Td>
              <p>{orDash(line.invoiced, quantity)}</p>
              {line.invoiced_before !== null && /[1-9]/.test(line.invoiced_before) && (
                <p className="text-note text-mut">
                  and {quantity(line.invoiced_before)} on earlier invoices
                </p>
              )}
            </Td>
            <Td>{orDash(line.order_price, price)}</Td>
            <Td>{orDash(line.invoice_price, price)}</Td>
            <Td>
              {line.outcome ? (
                <Badge {...LINE_OUTCOME[line.outcome]} />
              ) : (
                "Nothing to compare with"
              )}
            </Td>
          </Row>
        ))}
      </Table>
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

function DecisionLine({ decision, currency }: { decision: Decided; currency: string | null }) {
  const { approved_amount, invoice_total, reason_code, basis, reason } = decision;
  return (
    <div className="space-y-1 break-words whitespace-pre-wrap">
      <p className="flex flex-wrap items-center gap-2 font-medium">
        <Badge {...DECISION[decision.decision]} />
        {approved_amount !== null && <span>{money(approved_amount, currency)}</span>}
        <span>
          {decision.decided_by} · {moment(decision.created_at)}
        </span>
      </p>
      {decision.decision === "approve_with_adjustment" && invoice_total !== null && (
        <p>
          The invoice asked for {money(invoice_total, currency)}.
          {reason_code && ` ${REASON_CODE[reason_code]}.`}
        </p>
      )}
      {basis && <p>{basis}</p>}
      {reason && <p>{reason}</p>}
    </div>
  );
}

function Decisions({
  document,
  result,
  run,
  loading,
}: {
  document: Document;
  result: Schemas["ResultOut"];
  run: Run;
  loading: boolean;
}) {
  // A final one stands at the top, beside the result.
  const decisions = result.decisions.filter(({ decision }) => !isFinal(decision));
  if (result.options.length === 0 && decisions.length === 0) return null;
  return (
    <Card title="Decision">
      <ul className="space-y-3">
        {decisions.map((decision) => (
          <li key={decision.id}>
            <DecisionLine decision={decision} currency={run.currency} />
          </li>
        ))}
      </ul>
      {result.options.length > 0 && (
        <Decide document={document} result={result} run={run} loading={loading} />
      )}
    </Card>
  );
}

/** The server says what this person may do and why not. The page never works that out itself. */
function whyNot(options: Schemas["OptionOut"][], isMatched: boolean) {
  const refusal = (wanted: Decision) =>
    options.find(({ decision }) => decision === wanted)?.refusal ?? null;
  if (isMatched) return refusal("cleared");
  const approve = refusal("approve_as_invoiced");
  // To an AP Executive this one says more: who can do it instead.
  return approve?.code === "forbidden" ? refusal("cleared") : approve;
}

const FIELD: Record<string, string> = {
  reason: "Reason",
  approved_amount: "Amount",
  reason_code: "Why another amount",
  basis: "What the amount is based on",
};
const WRONG: Record<string, string> = {
  required: "is missing",
  not_positive: "must be more than 0",
  too_much: "is more than the invoice asks for",
};

const YES: Record<Decision, string> = {
  cleared: "Yes, clear it",
  approve_as_invoiced: "Yes, approve it",
  approve_with_adjustment: "Yes, approve it",
  hold: "Yes, hold it",
  reject: "Yes, reject it",
};

function question(
  { decision, approved_amount }: Schemas["DecisionIn"],
  total: string | null | undefined,
  vendor: string | null,
  currency: string | null,
) {
  const asksFor = total ? money(total, currency) : "an unknown amount";
  const whom = vendor ?? "this vendor";
  if (decision === "cleared") return `Clear ${asksFor} for ${whom}?`;
  if (decision === "reject") return `Reject this invoice of ${asksFor} from ${whom}?`;
  if (decision === "approve_as_invoiced") return `Approve ${asksFor} for ${whom}, as invoiced?`;
  return `Approve ${money(approved_amount ?? "", currency)} for ${whom}? The invoice asks for ${asksFor}.`;
}

function Question(props: {
  question: string;
  yes: string;
  disabled: boolean;
  onYes: () => void;
  onCancel: () => void;
}) {
  return (
    <div className="mt-3 max-w-xl space-y-3">
      <p role="alert" className="font-medium break-words">
        {props.question} This is final.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button look="main" disabled={props.disabled} onClick={props.onYes}>
          {props.yes}
        </Button>
        <Button onClick={props.onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function Decide(props: {
  document: Document;
  result: Schemas["ResultOut"];
  run: Run;
  loading: boolean;
}) {
  const { document, result, run } = props;
  const decide = useDecide(document.id);
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState("");
  const [isAdjusting, setAdjusting] = useState(false);
  const [amount, setAmount] = useState("");
  const [code, setCode] = useState("");
  const [basis, setBasis] = useState("");
  const [asked, setAsked] = useState<Schemas["DecisionIn"] | null>(null);
  const check = document.check_status;
  const isOutOfDate = check === "waiting" || check === "failed";
  const disabled = decide.isPending || props.loading || isOutOfDate;
  const error = decide.error instanceof ApiError ? decide.error : null;
  const isNewer = error?.code === "newer_result" || error?.code === "check_waiting";
  const may = (wanted: Decision) =>
    result.options.some(({ decision, refusal }) => decision === wanted && !refusal);
  const refusal = whyNot(result.options, run.outcome.startsWith("MATCHED"));
  const canDoAny = result.options.some(({ refusal }) => !refusal);
  const total = document.fields.find(({ name }) => name === "grand_total")?.value;

  function send(decision: Decision) {
    const text = reason.trim();
    const isMissing = !text && decision !== "cleared";
    setProblem(isMissing ? "Write a reason first" : "");
    if (isMissing) return;
    const body = { run_id: run.id, decision, reason: text || null };
    if (decision === "hold") decide.send(body, () => setReason(""));
    else setAsked(body); // final, so ask once
  }

  function sendAmount() {
    const typed = amount.trim();
    const wrong = !/^\d{1,15}(\.\d{1,2})?$/.test(typed)
      ? "Write the amount in figures, such as 1250.50"
      : !code
        ? "Choose why another amount is approved"
        : !basis.trim()
          ? "Write what the amount is based on"
          : "";
    setProblem(wrong);
    if (wrong) return;
    setAsked({
      run_id: run.id,
      decision: "approve_with_adjustment",
      reason: reason.trim() || null,
      approved_amount: typed,
      reason_code: code as Schemas["ReasonCode"],
      basis: basis.trim(),
    });
  }

  // A newer result needs a new look, so a question about the older one is gone.
  if (asked?.run_id === run.id) {
    return (
      <Question
        question={question(asked, total, document.vendor_name, run.currency)}
        yes={YES[asked.decision]}
        disabled={disabled}
        onYes={() => {
          setAsked(null);
          decide.send(asked);
        }}
        onCancel={() => setAsked(null)}
      />
    );
  }

  return (
    <div className="mt-3 max-w-xl space-y-3">
      {refusal && (
        <Notice tone="amber">
          <p>{refusal.why}.</p>
        </Notice>
      )}
      {total && canDoAny && <p>The invoice asks for {money(total, run.currency)}.</p>}
      {result.proposed_difference !== null && (
        <p>
          <span className="font-medium">Proposed, not a payable amount:</span>{" "}
          {money(result.proposed_difference, run.currency)} was billed above the order's prices and
          the quantities received or ordered, before tax.
        </p>
      )}
      {canDoAny && (
        <label className="block">
          Reason {may("cleared") ? "(not needed to clear)" : "(required)"}
          <textarea
            value={reason}
            onChange={(event) => setReason(event.target.value)}
            maxLength={1000}
            rows={3}
            className={INPUT}
          />
        </label>
      )}
      {isAdjusting && may("approve_with_adjustment") && (
        <fieldset className="space-y-3 rounded-box border border-line p-3">
          <legend className="px-1 font-medium">Approve another amount</legend>
          <label className="block">
            Amount to pay{run.currency && `, in ${run.currency}`}
            <input
              inputMode="decimal"
              autoComplete="off"
              value={amount}
              onChange={(event) => setAmount(event.target.value)}
              className={INPUT}
            />
          </label>
          <label className="block">
            Why another amount
            <select value={code} onChange={(event) => setCode(event.target.value)} className={INPUT}>
              <option value="">Choose</option>
              {Object.entries(REASON_CODE).map(([value, words]) => (
                <option key={value} value={value}>
                  {words}
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            What the amount is based on
            <textarea
              value={basis}
              onChange={(event) => setBasis(event.target.value)}
              placeholder="For example: the vendor confirmed that credit note CN-332 will follow"
              maxLength={1000}
              rows={2}
              className={INPUT}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <Button look="main" disabled={disabled} onClick={sendAmount}>
              Approve this amount
            </Button>
            <Button onClick={() => setAdjusting(false)}>Cancel</Button>
          </div>
        </fieldset>
      )}
      {problem && (
        <p role="alert" className="text-redink">
          {problem}
        </p>
      )}
      {decide.error && (
        <Notice tone={isNewer ? "amber" : "red"}>
          <p role="alert">
            {isNewer ? (
              "This invoice was checked again while you were looking at it. Nothing was saved. Read the new result above, then decide."
            ) : (
              <ErrorText error={decide.error} />
            )}
          </p>
          {error?.details?.map(({ field, problem }) => (
            <p key={field}>
              {FIELD[field] ?? field} {WRONG[problem] ?? "isn't right"}.
            </p>
          ))}
        </Notice>
      )}
      {isOutOfDate && canDoAny && (
        <p>
          {check === "failed"
            ? "The last check failed, so try it again before you decide."
            : "Something on this order changed, so it is being checked again. Wait for the new result before you decide."}
        </p>
      )}
      {canDoAny && (
        <>
          <div className="flex flex-wrap gap-2">
            {may("cleared") && (
              <Button look="main" disabled={disabled} onClick={() => send("cleared")}>
                Clear
              </Button>
            )}
            {may("approve_as_invoiced") && !isAdjusting && (
              <Button look="main" disabled={disabled} onClick={() => send("approve_as_invoiced")}>
                Approve as invoiced
              </Button>
            )}
            {may("approve_with_adjustment") && !isAdjusting && (
              <Button disabled={disabled} onClick={() => setAdjusting(true)}>
                Approve another amount
              </Button>
            )}
            {may("hold") && (
              <Button disabled={disabled} onClick={() => send("hold")}>
                Hold
              </Button>
            )}
            {may("reject") && (
              <Button look="danger" disabled={disabled} onClick={() => send("reject")}>
                Reject
              </Button>
            )}
          </div>
          <p className="text-note text-mut">
            {may("hold") || may("reject")
              ? "A hold can be followed by another decision. Everything else is final."
              : "This is final."}
          </p>
        </>
      )}
    </div>
  );
}
