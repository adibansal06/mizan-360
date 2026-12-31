/** Ask Mizan: a question, what the AI found with tools that only read, and what a person can do
 * next. The AI's sentences are plain text. Every link and every button is made here, from ids. */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import type { components } from "../api/schema";
import { MAX_QUESTION, useAsk, useConversation, useRetry, type Question } from "../ask";
import type { Me } from "../auth";
import { Explanation } from "../components/Explanation";
import { ErrorText, Loaded, Loading } from "../components/states";
import {
  Badge,
  Button,
  ButtonLink,
  Card,
  HINT,
  INPUT,
  LINK,
  Notice,
  NOTE,
  Page,
  ROWS,
} from "../components/ui";
import { VendorEmail } from "../components/VendorEmail";
import { listOf, useDocument, type Document } from "../documents";
import { useEmails } from "../emails";
import { money, shortDay } from "../format";
import { ASK_ERROR, CANNOT, DECIDED_BY, sectionId, STEP } from "../words";

type Schemas = components["schemas"];
type Source = Schemas["AnswerSource"];
type Row = Schemas["InvoiceRow"];
type Action = Schemas["ActionOut"];

const ABOUT = "It finds, explains and prepares. You always press the button yourself, and it never decides.";
const LONG_WAIT_MS = 10_000;

/** Which ones depends on the role: no invoice ever waits for an Admin, and an Admin sends none. */
const SUGGESTED: Record<Schemas["Role"], string[]> = {
  clerk: [
    "Which invoices are waiting for me?",
    "Which invoices are on hold, and why?",
    "Which supplier causes the most problems?",
    "How do I clear an invoice?",
    "Show me all the vendors",
    "Draft an email about a stopped invoice",
  ],
  manager: [
    "Which invoices are waiting for me?",
    "Which invoices are on hold, and why?",
    "Which supplier causes the most problems?",
    "How do I approve an invoice?",
    "Show me all the vendors",
    "Draft an email about a stopped invoice",
  ],
  admin: [
    "Which invoices need a decision?",
    "Which invoices are on hold, and why?",
    "Which supplier causes the most problems?",
    "How do I connect the Google Sheet?",
    "Show me all the vendors",
    "How many invoices were uploaded this month?",
  ],
};

export function Ask({ id, me }: { id: string | null; me: Me }) {
  const query = useConversation(id);
  const ask = useAsk(id);
  const questions = query.data?.questions ?? [];
  const isWaiting = questions.some(({ state }) => state === "waiting");
  const isBusy = ask.isPending || isWaiting;
  return (
    <div className="mx-auto max-w-215">
      <Page
        title="Ask Mizan"
        below={ABOUT}
        actions={id !== null && <ButtonLink to="/ask">New question</ButtonLink>}
      >
        {id !== null && (
          <Loaded query={query}>
            {({ questions: all }) => (
              <ol className="space-y-5.5">
                {all.map((question, n) => (
                  <li key={question.id} className="space-y-5.5">
                    <h2 className="ml-auto w-fit max-w-[92%] rounded-card rounded-br-none bg-navon px-4.5 py-3 text-base font-semibold break-words text-navink">
                      <span className="sr-only">You asked: </span>
                      {question.question}
                    </h2>
                    <Answer
                      question={question}
                      me={me}
                      isLast={n === all.length - 1}
                      isBusy={isBusy}
                      onChoose={ask.send}
                    />
                  </li>
                ))}
              </ol>
            )}
          </Loaded>
        )}
        <Box label={id === null ? "Your question" : "Ask something else"} ask={ask} isBusy={isBusy} />
        {id === null && (
          <section className="space-y-3">
            <h2>Try one of these</h2>
            <ul className="grid gap-3 md:grid-cols-2">
              {SUGGESTED[me.role].map((question) => (
                <li key={question}>
                  <button
                    type="button"
                    disabled={isBusy}
                    onClick={() => ask.send(question)}
                    className="min-h-14 w-full rounded-box border border-line bg-card px-4.5 py-3 text-left font-medium enabled:hover:bg-hov disabled:opacity-60"
                  >
                    {question}
                  </button>
                </li>
              ))}
            </ul>
          </section>
        )}
      </Page>
    </div>
  );
}

function Box(props: { label: string; ask: ReturnType<typeof useAsk>; isBusy: boolean }) {
  const { label, ask, isBusy } = props;
  // "Ask about this invoice" brings the invoice's number and vendor. The person writes the rest.
  const state = useLocation().state as { question?: unknown } | null;
  const [text, setText] = useState(typeof state?.question === "string" ? state.question : "");
  const input = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (typeof state?.question === "string") input.current?.focus();
  }, [state]);
  return (
    <Card>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (text.trim() && !isBusy) ask.send(text.trim(), () => setText(""));
        }}
      >
        <div className="flex items-end gap-2.5">
          <label className="block min-w-0 grow">
            {label}
            <input
              ref={input}
              required
              maxLength={MAX_QUESTION}
              autoComplete="off"
              placeholder="For example: which invoices are on hold, and why?"
              value={text}
              onChange={(event) => setText(event.target.value)}
              className={INPUT}
            />
          </label>
          <Button type="submit" look="main" disabled={isBusy}>
            Ask
          </Button>
        </div>
        <p className={HINT}>
          Please don't type personal or bank details. Your question goes to Google's AI.
        </p>
        {ask.error && (
          <p role="alert" className="mt-2 text-redink">
            <ErrorText error={ask.error} />
          </p>
        )}
      </form>
    </Card>
  );
}

// ---- One answer ----

function Answer(props: {
  question: Question;
  me: Me;
  isLast: boolean;
  isBusy: boolean;
  onChoose: (choice: string) => void;
}) {
  const { question, me, isLast, isBusy, onChoose } = props;
  const { state, action, help } = question;
  // A help topic alone is its own card, as the person asked for nothing else.
  const isWaiting = state === "waiting";
  return (
    <>
      <Card>
        {/* Always there, so that a screen reader hears it change. */}
        <div role="status">
          {isWaiting ? <Waiting question={question} /> : <span className="sr-only">The answer is here.</span>}
        </div>
        <div className="space-y-4">
          {!isWaiting && <Ended question={question} />}
          <Sentences question={question} />
          {question.asked_back && (
            <>
              <p className="font-semibold break-words">{question.asked_back}</p>
              {question.choices.length > 0 && (
                <ul className="flex flex-wrap gap-2">
                  {question.choices.map((choice) => (
                    <li key={choice}>
                      <Button disabled={!isLast || isBusy} onClick={() => onChoose(choice)}>
                        {choice}
                      </Button>
                    </li>
                  ))}
                </ul>
              )}
              {isLast && <p className={NOTE}>Or write your own answer below.</p>}
            </>
          )}
          <Invoices found={question.invoices} />
          {question.analyses.map((analysis, n) => (
            <Numbers key={n} analysis={analysis} />
          ))}
          {question.vendors && <Vendors list={question.vendors} />}
          {help && <Help help={help} isLast={isLast} />}
          {question.keyword_only && (
            <Notice tone="amber">
              <p className="font-medium">Keyword search only</p>
              <p>The policies weren't searched by meaning, so a section that matters may be missing.</p>
            </Notice>
          )}
          <HowFound question={question} />
        </div>
      </Card>
      {action && <Prepared action={action} me={me} />}
    </>
  );
}

function Waiting({ question }: { question: Question }) {
  const { asked_at, started_at, steps } = question;
  const [isLong, setLong] = useState(false);
  useEffect(() => {
    if (started_at !== null) return;
    const left = Date.parse(asked_at) + LONG_WAIT_MS - Date.now();
    const timer = setTimeout(() => setLong(true), Math.max(left, 0));
    return () => clearTimeout(timer);
  }, [asked_at, started_at]);
  const last = steps.at(-1);
  return (
    <>
      <p className="font-semibold break-words">
        {started_at === null
          ? isLong
            ? "Mizan is still busy with other work. Your question is next."
            : "Your question is on its way…"
          : last
            ? `${last.said}: ${last.found}. Choosing the next step…`
            : "Reading your question…"}
      </p>
      <p className={`mt-1 ${NOTE}`}>You can leave this page. The answer will be here when you come back.</p>
    </>
  );
}

/** Why there is no answer, or not a whole one. */
function Ended({ question }: { question: Question }) {
  const { state, error, cannot, left_out, sentences, steps } = question;
  const retry = useRetry(question);
  if (cannot) {
    const { title, what } = CANNOT[cannot];
    return (
      <div>
        <p className="font-semibold">{title}</p>
        <p className={`mt-1 ${NOTE}`}>{what}</p>
      </div>
    );
  }
  if (state === "failed" || state === "unusable") {
    const { title, what } = ASK_ERROR[error ?? "internal_error"];
    return (
      <Notice tone="amber">
        <p className="font-medium">
          {state === "unusable" ? "The AI gave no usable answer" : title}
        </p>
        <p>
          {state === "unusable" ? "Try again, or ask it in other words." : what}
          {steps.length > 0 && " What Mizan had already found is below."}
        </p>
        <Button disabled={retry.isPending} onClick={retry.send}>
          Retry
        </Button>
        {retry.error && (
          <p role="alert">
            <ErrorText error={retry.error} />
          </p>
        )}
      </Notice>
    );
  }
  if (left_out === 0) return null;
  const these = left_out === 1 ? "1 sentence of the AI was" : `${left_out} sentences of the AI were`;
  return (
    <p className={sentences.length === 0 ? "" : NOTE}>
      {these} left out, because {left_out === 1 ? "it" : "they"} didn't pass Mizan's check.
      {sentences.length === 0 && steps.length > 0 && " This is what Mizan found:"}
    </p>
  );
}

// ---- Sentences and their sources ----

function Sentences({ question }: { question: Question }) {
  if (question.sentences.length === 0) return null;
  return (
    <ul className="space-y-3.5">
      {question.sentences.map(({ text, sources }, n) => (
        <li key={n} className="break-words">
          <p>{text}</p>
          <Sources sources={sources} rows={question.invoices.rows} />
        </li>
      ))}
    </ul>
  );
}

const invoicePage = ({ document_id, has_result }: Pick<Row, "document_id" | "has_result">) =>
  `/documents/${document_id}${has_result ? "/result" : ""}`;

/** The page behind a source. None for a help topic or a card: it is on this page. */
function linkTo(source: Source, rows: Row[]): { name: string; to: string } | null {
  const { kind, label, filters, document_id, vendor_id, heading } = source;
  if (kind === "search" || kind === "analysis") {
    return filters && { name: "Open this list", to: listOf(given(filters)) };
  }
  if (kind === "invoice" && document_id) {
    const row = rows.find((each) => each.document_id === document_id);
    const to = invoicePage(row ?? { document_id, has_result: false });
    return { name: `Invoice ${label}`, to };
  }
  if (kind === "policy" && document_id) {
    return { name: label, to: `/policies/${document_id}#${sectionId(heading ?? "")}` };
  }
  if (kind === "vendor" && vendor_id) return { name: label, to: listOf({ vendor_id }) };
  return null;
}

/** Only the filters that are set. */
const given = (filters: Schemas["ListFilters"]) =>
  Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== null)) as Parameters<
    typeof listOf
  >[0];

function Sources({ sources, rows }: { sources: Source[]; rows: Row[] }) {
  const links = new Map(
    sources.flatMap((source) => {
      const link = linkTo(source, rows);
      return link ? [[link.to, link.name] as const] : [];
    }),
  );
  if (links.size === 0) return null;
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 text-note">
      {[...links].map(([to, name]) => (
        <Link key={to} to={to} className={LINK}>
          {name}
        </Link>
      ))}
    </p>
  );
}

// ---- What code shows, straight from the database ----

const BOX = `rounded-box border border-line ${ROWS}`;
const BOX_ROW =
  "flex flex-col items-start gap-2 px-4 py-3.5 md:flex-row md:items-center md:justify-between md:gap-4";

function Invoices({ found }: { found: Schemas["InvoicesOut"] }) {
  const { rows, total, filters } = found;
  if (rows.length === 0) return null;
  const others = total !== null && total > rows.length;
  return (
    <section aria-label="The invoices" className="space-y-2">
      <ul className={BOX}>
        {rows.map((row) => (
          <li key={row.document_id} className={BOX_ROW}>
            <div className="min-w-0">
              <Link to={invoicePage(row)} className={`font-semibold break-words ${LINK}`}>
                {row.number ?? "Without a number"}
              </Link>
              <p className={`break-words ${NOTE}`}>
                {/* "Pvt. Ltd." has its full stop already. */}
                {(row.vendor ?? "Vendor not known").replace(/\.$/, "")}.{" "}
                {row.last_decision
                  ? `${DECIDED_BY[row.last_decision.decision]} ${row.last_decision.decided_by}, ${shortDay(row.last_decision.decided_at)}`
                  : "Nobody has decided yet"}
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-4">
              {row.step && <Badge label={STEP[row.step].label} tone={STEP[row.step].tone} />}
              <span className="font-semibold whitespace-nowrap">
                {row.total === null ? "Total not certain" : money(row.total, row.currency)}
              </span>
            </div>
          </li>
        ))}
      </ul>
      {others && filters && (
        <p className={NOTE}>
          {rows.length} of {total}.{" "}
          <Link to={listOf(given(filters))} className={LINK}>
            Open this list
          </Link>
        </p>
      )}
    </section>
  );
}

function Numbers({ analysis }: { analysis: Schemas["Analysis"] }) {
  const { title, words, change, bars, notes, opens } = analysis;
  return (
    <section className="space-y-3">
      <h3 className="text-heading">{title}</h3>
      {bars.length === 0 && (
        <p>
          {opens ? (
            <Link to={listOf(given(opens))} className={`font-semibold ${LINK}`}>
              {words}
            </Link>
          ) : (
            words
          )}
        </p>
      )}
      {change && <p>{change}</p>}
      <ul className="space-y-3">
        {bars.map((bar) => (
          <li key={bar.label}>
            <div className="flex justify-between gap-3">
              {bar.opens ? (
                <Link to={listOf(given(bar.opens))} className={`min-w-0 font-semibold break-words ${LINK}`}>
                  {bar.label}
                </Link>
              ) : (
                <span className="min-w-0 font-semibold break-words">{bar.label}</span>
              )}
              <span className="shrink-0 text-right">
                {bar.words}
                {bar.few && <span className={`block ${NOTE}`}>few invoices</span>}
              </span>
            </div>
            <div aria-hidden="true" className="mt-1.5 h-1.75 rounded-full bg-soft">
              <div className="h-full rounded-full bg-pri" style={{ width: `${bar.size * 100}%` }} />
            </div>
          </li>
        ))}
      </ul>
      {notes.map((note) => (
        <p key={note} className={`break-words ${NOTE}`}>
          {note}
        </p>
      ))}
    </section>
  );
}

function Vendors({ list }: { list: Schemas["VendorsFound"] }) {
  const invoices = (n: number) => (n === 1 ? "1 invoice" : `${n} invoices`);
  return (
    <section aria-label="The vendors" className="space-y-2">
      <ul className={BOX}>
        {list.rows.map((vendor) => (
          <li key={vendor.id} className={BOX_ROW}>
            <div className="min-w-0">
              <Link to={listOf({ vendor_id: vendor.id })} className={`font-semibold break-words ${LINK}`}>
                {vendor.name ?? "Name not readable"}
              </Link>
              <p className={NOTE}>
                {invoices(vendor.invoices)}, {vendor.stopped} stopped.{" "}
                {vendor.has_address ? "Has an email address" : "No email address"}
              </p>
            </div>
            <Badge
              label={vendor.is_confirmed ? "Confirmed" : "Not confirmed yet"}
              tone={vendor.is_confirmed ? "green" : "amber"}
            />
          </li>
        ))}
      </ul>
      {list.total > list.rows.length && (
        <p className={NOTE}>
          The first {list.rows.length} of {list.total} vendors.
        </p>
      )}
    </section>
  );
}

/** The button only opens a page. It fills in nothing, and presses nothing. */
function Help({ help, isLast }: { help: Schemas["HelpOut"]; isLast: boolean }) {
  return (
    <section className="space-y-3.5">
      <h3 className="text-heading">{help.title}</h3>
      <ol className="list-decimal space-y-2 pl-6">
        {help.steps.map((step) => (
          <li key={step} className="break-words">
            {step}
          </li>
        ))}
      </ol>
      <ButtonLink look={isLast ? "main" : "plain"} to={help.page}>
        {help.button}
      </ButtonLink>
      <p className={NOTE}>
        {help.allowed ? "" : `Only ${help.who_may} can do this. `}Ask Mizan shows the way, but never
        decides.
      </p>
    </section>
  );
}

function HowFound({ question }: { question: Question }) {
  const { steps, sentences, analyses, state } = question;
  if (steps.length === 0) return null;
  let who: ReactNode = null;
  if (state !== "waiting" && sentences.length > 0) {
    who = analyses.length
      ? "Code counted every number. The AI chose what to count and wrote the sentences."
      : "The AI wrote the sentences. Every number, name and decision comes straight from the database.";
  }
  return (
    <details className="border-t border-line2 pt-2" open={steps.length > 1 || state === "waiting"}>
      <summary className="text-note font-semibold text-mut">
        How Mizan found this: {steps.length === 1 ? "1 step" : `${steps.length} steps`}
      </summary>
      <ol className={`mt-1 list-decimal space-y-1.5 pl-6 ${NOTE}`}>
        {steps.map(({ said, found }, n) => (
          <li key={n} className="break-words">
            {said}: {found}
          </li>
        ))}
      </ol>
      {who && <p className={`mt-3 ${NOTE}`}>{who}</p>}
    </details>
  );
}

// ---- What Mizan has ready. Only a click starts it ----

/** The same card as on the invoice, read fresh: an old conversation shows an email that was sent
 * meanwhile. */
function Prepared({ action, me }: { action: Action; me: Me }) {
  const query = useDocument(action.document_id);
  const name = `Invoice ${action.number ?? "without a number"}`;
  if (action.out_of_date) {
    return (
      <Notice tone="amber">
        <p>
          This invoice was checked again since, so there is no card here any more.{" "}
          <Link to={`/documents/${action.document_id}/result`} className={LINK}>
            {name}
          </Link>
        </p>
      </Notice>
    );
  }
  if (query.data === undefined && query.error === null) return <Loading />;
  return (
    <Loaded query={query}>
      {(document) =>
        action.kind === "email" ? (
          <Email document={document} run_id={action.run_id} me={me} />
        ) : (
          <Explanation document={document} run_id={action.run_id} me={me} />
        )
      }
    </Loaded>
  );
}

function Email({ document, run_id, me }: { document: Document; run_id: string; me: Me }) {
  const query = useEmails(document, run_id);
  const navigate = useNavigate();
  return (
    <VendorEmail
      document={document}
      run_id={run_id}
      me={me}
      query={query}
      onPlace={(place) => void navigate(`/documents/${document.id}/result#${place}`)}
    />
  );
}
