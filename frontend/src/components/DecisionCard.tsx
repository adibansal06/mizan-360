/** What a person decides about an invoice, and what was decided. The server says who may do what,
 * and why not. This card never works that out itself. */
import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/client";
import type { components } from "../api/schema";
import { useDecide, type Document } from "../documents";
import { moment, money, shownAs } from "../format";
import { CHOICE, DECISION, fieldWords, inSentence, MARK, REASON_CODE, TYPE } from "../words";
import { ErrorText } from "./states";
import { Badge, Button, Card, INPUT, LINK, Notice, NOTE, Problem, ROWS } from "./ui";

type Schemas = components["schemas"];
type Run = Schemas["RunOut"];
type ByPerson = Schemas["ByPersonOut"];
type Decided = Schemas["DecisionOut"];
type Decision = Schemas["Decision"];
type Props = {
  document: Document;
  result: Schemas["ResultOut"];
  run: Run;
  loading: boolean;
  onSend: () => void;
};

export function DecisionCard({ children, ...props }: Props & { children?: ReactNode }) {
  const { result, run } = props;
  const { decisions, options, by_people } = result;
  if (decisions.length + options.length + by_people.length === 0 && !children) return null;
  return (
    <Card title={options.some(({ refusal }) => !refusal) ? "Your decision" : "Decision"}>
      <div className="space-y-4">
        {decisions.length > 0 && (
          <ul className={ROWS}>
            {decisions.map((decision) => (
              <li key={decision.id} className="py-3 first:pt-0 last:pb-0">
                <DecisionLine decision={decision} currency={run.currency} />
              </li>
            ))}
          </ul>
        )}
        {children}
        <ByPeople items={by_people} currency={run.currency} />
        {options.length > 0 && <Decide {...props} />}
      </div>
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
      </p>
      <p className={NOTE}>
        {decision.decided_by}, {moment(decision.created_at)}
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

/** It blocks nothing, but whoever decides should know that a person gave or changed these. */
function ByPeople({ items, currency }: { items: ByPerson[]; currency: string | null }) {
  if (items.length === 0) return null;
  return (
    <section className="space-y-2">
      <h3 className="font-semibold">Look at these before you decide</h3>
      <ul className={ROWS}>
        {items.map((item) => (
          <li
            key={[item.document_id, item.kind, item.line, item.name].join()}
            className="space-y-1.5 py-2.5 break-words first:pt-0"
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
    </section>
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
  if (decision === "cleared") return `Clear ${asksFor} for ${whom}? This is final.`;
  if (decision === "hold")
    return `Hold this invoice of ${asksFor} from ${whom}? Another decision can follow.`;
  if (decision === "reject")
    return `Reject this invoice of ${asksFor} from ${whom}? This is final.`;
  if (decision === "approve_as_invoiced")
    return `Approve ${asksFor} for ${whom}, as invoiced? This is final.`;
  return `Approve ${money(approved_amount ?? "", currency)} for ${whom}? The invoice asks for ${asksFor}. This is final.`;
}

function Decide({ document, result, run, loading, onSend }: Props) {
  const decide = useDecide(document.id);
  const [chosen, setChosen] = useState<Decision | null>(null);
  const [reason, setReason] = useState("");
  const [problem, setProblem] = useState("");
  const [amount, setAmount] = useState(""); // never filled in for the person
  const [code, setCode] = useState("");
  const [basis, setBasis] = useState("");
  const [asked, setAsked] = useState<Schemas["DecisionIn"] | null>(null);
  const check = document.check_status;
  const isOutOfDate = check === "waiting" || check === "failed";
  const disabled = decide.isPending || loading || isOutOfDate;
  const error = decide.error instanceof ApiError ? decide.error : null;
  const isNewer = error?.code === "newer_result" || error?.code === "check_waiting";
  const allowed = result.options.filter(({ refusal }) => !refusal).map(({ decision }) => decision);
  const refusal = whyNot(result.options, run.outcome.startsWith("MATCHED"));
  const choice = chosen && allowed.includes(chosen) ? chosen : null;
  const total = document.fields.find(({ name }) => name === "grand_total")?.value;

  function review() {
    const typed = amount.trim();
    const isAmount = choice === "approve_with_adjustment";
    const wrong = !choice
      ? "Choose what should happen first"
      : isAmount && !/^\d{1,15}(\.\d{1,2})?$/.test(typed)
        ? "Write the amount in figures, such as 1250.50"
        : isAmount && !code
          ? "Choose why another amount is approved"
          : isAmount && !basis.trim()
            ? "Write what the amount is based on"
            : !isAmount && choice !== "cleared" && !reason.trim()
              ? "Write a reason first"
              : "";
    setProblem(wrong);
    if (wrong || !choice) return;
    setAsked({
      run_id: run.id,
      decision: choice,
      reason: reason.trim() || null,
      ...(isAmount && {
        approved_amount: typed,
        reason_code: code as Schemas["ReasonCode"],
        basis: basis.trim(),
      }),
    });
  }

  // A newer result needs a new look, so a question about the older one is gone.
  if (asked?.run_id === run.id) {
    return (
      <div className="space-y-3">
        <p role="alert" className="font-medium break-words">
          {question(asked, total, document.vendor_name, run.currency)}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button
            look="main"
            disabled={disabled}
            onClick={() => {
              setAsked(null);
              onSend();
              decide.send(asked, () => {
                setReason("");
                setChosen(null);
              });
            }}
          >
            {YES[asked.decision]}
          </Button>
          <Button onClick={() => setAsked(null)}>Cancel</Button>
        </div>
      </div>
    );
  }

  const reasonField = (hint: string) => (
    <label className="block">
      Reason {hint}
      <textarea
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        maxLength={1000}
        rows={3}
        className={INPUT}
      />
    </label>
  );

  return (
    <div className="space-y-3">
      {refusal && (
        <Notice tone="amber">
          <p>{refusal.why}.</p>
        </Notice>
      )}
      {total && allowed.length > 0 && <p>The invoice asks for {money(total, run.currency)}.</p>}
      {allowed.length > 0 && (
        <fieldset>
          <legend className={NOTE}>What should happen?</legend>
          {allowed.map((decision) => (
            <label key={decision}>
              <input
                type="radio"
                name="decision"
                checked={choice === decision}
                onChange={() => {
                  setChosen(decision);
                  setProblem("");
                }}
              />
              {CHOICE[decision]}
            </label>
          ))}
        </fieldset>
      )}
      {result.proposed_difference !== null && (
        <p className={NOTE}>
          <span className="font-semibold">Proposed, not a payable amount:</span>{" "}
          {money(result.proposed_difference, run.currency)} was billed above the order's prices and
          the quantities received or ordered, before tax.
        </p>
      )}
      {choice === "approve_with_adjustment" && (
        <>
          <label className="block">
            Amount to pay{run.currency && `, in ${run.currency === "INR" ? "rupees" : run.currency}`}
            <input
              inputMode="decimal"
              autoComplete="off"
              placeholder="You enter this"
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
              rows={3}
              className={INPUT}
            />
          </label>
          {reasonField("(optional)")}
        </>
      )}
      {choice === "cleared" && reasonField("(not needed to clear)")}
      {choice && !["cleared", "approve_with_adjustment"].includes(choice) && reasonField("(required)")}
      {problem && <Problem>{problem}</Problem>}
      {decide.error && (
        <Notice tone={isNewer ? "amber" : "red"}>
          <p role="alert">
            {isNewer ? (
              "This invoice was checked again while you were looking at it. Nothing was saved. Read the new result, then decide."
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
      {isOutOfDate && allowed.length > 0 && (
        <p>
          {check === "failed"
            ? "The last check failed, so try it again before you decide."
            : "Something on this order changed, so it is being checked again. Wait for the new result before you decide."}
        </p>
      )}
      {allowed.length > 0 && (
        <>
          <Button look="main" wide disabled={disabled} onClick={review}>
            Review and confirm
          </Button>
          <p className={NOTE}>
            {allowed.includes("hold") || allowed.includes("reject")
              ? "A hold can be followed by another decision. Everything else is final."
              : "This is final."}
          </p>
        </>
      )}
    </div>
  );
}
