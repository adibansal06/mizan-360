/** The top of an invoice: what is true about it now, in one look. */
import type { components } from "../api/schema";
import type { Document } from "../documents";
import type { Email, Emails } from "../emails";
import { money, quantity, shortDay } from "../format";
import { DECISION, isFinal, NEXT, outcomeWords, STATUS } from "../words";
import { Badge, NOTE } from "./ui";

type Schemas = components["schemas"];
type Run = Schemas["RunOut"];
type Result = Schemas["ResultOut"];
export type EmailQuery = { data?: Emails; isPending: boolean };

const agrees = (outcome: Schemas["Outcome"] | null) =>
  outcome === "MATCHED" || outcome === "MATCHED_WITHIN_TOLERANCE";

/** Not a problem of this invoice, so it never stands in front of one. */
export const isUnbuilt = ({ code }: Schemas["ReasonOut"]) => code === "checks_not_built";
export const problemsOf = (run: Run) =>
  run.reasons.filter((reason) => !agrees(reason.outcome) && !isUnbuilt(reason));

export const nameOf = ({ description, item_code, line }: Schemas["LineResultOut"]) =>
  description ?? item_code ?? `Line ${line}`;

const billedBefore = ({ invoiced_before: before }: Schemas["LineResultOut"]) =>
  before !== null && /[1-9]/.test(before) ? before : null;
export const earlierWords = (line: Schemas["LineResultOut"]) => {
  const before = billedBefore(line);
  return before === null ? null : `and ${quantity(before)} on earlier invoices`;
};

/** The stored sentence, with GSTIN and GST in capitals in the names of the values. */
export const sentenceOf = ({ rule, sentence }: Pick<Schemas["ReasonOut"], "rule" | "sentence">) => {
  if (rule !== "TRUST_GATE") return sentence;
  const [names = "", ...others] = sentence.split(" on ");
  return [names.replace(/\b([cis]?gst|gstin)\b/gi, (name) => name.toUpperCase()), ...others].join(" on ");
};

/** The first sentence, and what follows. Only where one of our own sentences starts, because a point
 * also stands inside a name: "Pvt. Ltd." */
function split(text: string) {
  const at = text.search(/(?<=\.) (?=(Until then|A person|Mizan|The|It|They|On) )/);
  return at < 0 ? { title: text } : { title: text.slice(0, at), rest: text.slice(at + 1) };
}

/** The first problem in one line, from what the check has stored. */
function headline(run: Run): { title: string; rest?: string } {
  const [first] = problemsOf(run);
  if (!first) return { title: "Everything that was checked agrees." };
  const numbers = inNumbers(run, first);
  return numbers === null ? split(sentenceOf(first)) : { title: numbers };
}

function inNumbers(run: Run, first: Schemas["ReasonOut"]) {
  const line = run.lines.find((each) => each.line === first.line);
  if (!line) return null;
  const { invoiced, accepted, ordered, order_price, invoice_price } = line;
  const isReceived = first.rule === "QTY_VS_RECEIVED";
  const limit = isReceived ? accepted : first.rule === "QTY_VS_ORDERED" ? ordered : null;
  if (invoiced !== null && limit !== null) {
    const billed = [`billed ${quantity(invoiced)}`, earlierWords(line)].filter(Boolean).join(", ");
    return `${nameOf(line)}: ${billed}, ${isReceived ? "accepted" : "ordered"} ${quantity(limit)}`;
  }
  if (first.rule === "PRICE_VARIANCE" && order_price !== null && invoice_price !== null) {
    const price = (text: string) => money(text, run.currency);
    return `${nameOf(line)}: billed at ${price(invoice_price)}, ordered at ${price(order_price)}`;
  }
  return null;
}

export function InvoiceTop(props: { document: Document; result: Result; emails: EmailQuery }) {
  const { document, result, emails } = props;
  const { run, next_step } = result;
  const { title, rest } = run ? headline(run) : { title: "This invoice has no result yet." };
  const decision = result.decisions.at(-1)?.decision;
  const total = document.fields.find(({ name }) => name === "grand_total")?.value ?? null;
  const currency = document.fields.find(({ name }) => name === "currency")?.value ?? null;
  return (
    <section
      aria-label="Where this invoice stands"
      className="rounded-card border border-line bg-card p-5 shadow-xs md:p-6"
    >
      <div className="flex flex-wrap items-start justify-between gap-x-8 gap-y-3">
        <div className="min-w-0 max-w-3xl space-y-1.5">
          <p>
            <Badge {...(run ? outcomeWords(run.outcome, decision) : STATUS[document.status])} />
          </p>
          <p className="text-heading font-semibold break-words md:text-lead">
            {title}
          </p>
          {rest && <p className="break-words">{rest}</p>}
          <p className={`break-words ${NOTE}`}>
            {document.vendor_name && `${document.vendor_name.replace(/\.$/, "")}. `}
            {NEXT[next_step.step]}
          </p>
        </div>
        <div>
          <p className={NOTE}>Invoice total</p>
          <p className="text-lead font-bold">
            {total === null ? "Not certain" : money(total, run?.currency ?? currency)}
          </p>
        </div>
      </div>
      <ol className="mt-5 grid grid-cols-2 gap-x-3 gap-y-4 border-t border-line2 pt-4.5 md:grid-cols-5">
        <StepOf name="Read" {...readStep(document)} />
        <StepOf name="Compared" {...comparedStep(document, run)} />
        <StepOf name="Supplier" {...supplierStep(result, emails)} />
        <StepOf name="Decision" {...decisionStep(result)} />
        <StepOf name="Google Sheet" {...sheetStep(result)} />
      </ol>
    </section>
  );
}

// ---- The five steps. Each says what is true, also if it failed or isn't needed. ----

type State = "done" | "now" | "later" | "wrong";
type Said = { state: State; words: string };
const said = (state: State, words: string): Said => ({ state, words });

const CIRCLE: Record<State, string> = {
  done: "border-pri bg-pri text-on",
  now: "border-pri text-pri",
  later: "border-field",
  wrong: "border-redink text-redink",
};

function StepOf({ name, state, words }: Said & { name: string }) {
  return (
    <li aria-current={state === "now" ? "step" : undefined} className="flex min-w-0 gap-2.5">
      <span
        aria-hidden="true"
        className={`mt-px flex size-6 shrink-0 items-center justify-center rounded-full border-2 ${CIRCLE[state]}`}
      >
        <svg width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
          {state === "done" && <path d="m2.5 7.5 3 3 6-6.5" />}
          {state === "now" && <circle cx="7" cy="7" r="4" fill="currentColor" stroke="none" />}
          {state === "wrong" && <path d="M7 2.5v5M7 11v.1" />}
        </svg>
      </span>
      <span className="min-w-0">
        <span className="block font-semibold">{name}</span>
        <span className={`block break-words ${NOTE}`}>{words}</span>
      </span>
    </li>
  );
}

function readStep({ status, created_at, type_mismatch }: Document): Said {
  if (status === "failed") return said("wrong", "It couldn't be read");
  if (status === "uploaded") return said("now", "Waiting to be read");
  if (status === "processing") return said("now", "Being read");
  if (type_mismatch) return said("now", "Which type is it?");
  if (status === "needs_review") return said("done", "Some values to check");
  return said("done", `Uploaded ${shortDay(created_at)}`);
}

function comparedStep({ check_status }: Document, run: Run | null): Said {
  if (check_status === "waiting") return said("now", run ? "Being compared again" : "Being compared");
  if (check_status === "failed") return said("wrong", "The last check failed");
  if (!run) return said("later", "Not yet");
  const count = problemsOf(run).length;
  return said("done", count === 0 ? "No problem" : count === 1 ? "1 problem" : `${count} problems`);
}

function supplierStep({ run, decisions, case: case_ }: Result, { data, isPending }: EmailQuery): Said {
  if (!run) return said("later", "Not asked");
  if (!data) return said("later", isPending ? "Loading…" : "Couldn't be loaded");
  const last = (...states: Email["state"][]) =>
    data.emails.find(({ state }) => states.includes(state));
  if (last("unknown")) return said("wrong", "Not sure it was sent");
  if (last("queued", "sending")) return said("now", "Being sent");
  const since = case_?.waiting_for_supplier_since;
  if (since) return said("now", `Waiting since ${shortDay(since)}`);
  if (last("failed")) return said("wrong", "Not sent: it failed");
  const sent = last("sent");
  if (sent?.sent_at) return said("done", `Asked on ${shortDay(sent.sent_at)}`);
  if (decisions.some(({ decision }) => isFinal(decision))) return said("later", "Not asked");
  if (last("writing", "draft", "confirmed")) return said("later", "A draft, not sent yet");
  return said("later", data.about ? "Not asked yet" : data.ask_first.length > 0 ? "Our own team first" : "Not needed");
}

const BEFORE_DECISION: Record<Schemas["Step"], Said> = {
  check_values: said("later", "After the check of the values"),
  clear: said("now", "Ready to clear"),
  missing_document: said("later", "After the order or receipt"),
  unread: said("later", "After it is read"),
  decide: said("now", "Needed now"),
  confirm_vendor: said("later", "After the vendor is confirmed"),
  on_hold: said("now", "On hold"),
  supplier: said("later", "After the supplier's answer"),
  reading: said("later", "After it is compared"),
  decided: said("done", "Decided"),
};

function decisionStep({ decisions, next_step }: Result): Said {
  const last = decisions.at(-1)?.decision;
  if (last && isFinal(last)) return said("done", DECISION[last].label);
  return BEFORE_DECISION[next_step.step];
}

const IN_SHEET: Record<Schemas["SyncStatus"], Said> = {
  queued: said("now", "Being written"),
  written: said("done", "Written"),
  failed: said("wrong", "Not written: it failed"),
  conflict: said("now", "Needs your choice"),
  row_missing: said("now", "Needs your choice"),
  left_out: said("later", "Left out"),
  paused: said("wrong", "Not written: paused"),
  needs_reconnect: said("wrong", "Not written: Google must be connected again"),
  superseded: said("later", "Replaced by a later decision"),
};

function sheetStep({ decisions, sync }: Result): Said {
  if (sync) return IN_SHEET[sync.status];
  return said("later", decisions.length > 0 ? "Not sent there" : "After the decision");
}
