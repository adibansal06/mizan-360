/** An email to the vendor: whether it helps, the draft, the last look, and what became of it. It
 * changes neither the result nor a decision. */
import { createContext, useContext, useEffect, useRef, useState } from "react";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import {
  canConfirmVendor,
  canEditContacts,
  canWork,
  useDocumentVendor,
  type Document,
} from "../documents";
import {
  useChangeEmail,
  useDraftEmail,
  type useEmails,
  useSendEmail,
  useSettleEmail,
  type Email,
  type Emails,
} from "../emails";
import { moment } from "../format";
import { ASK_FIRST, ASK_WHICH_VENDOR, BEFORE, EMAIL_ERROR, REQUEST, TEMPLATE_BECAUSE } from "../words";
import { ErrorText } from "./states";
import { Button, Card, INPUT, Notice } from "./ui";
import { ADDRESS_ID, CONFIRM_ID, VENDOR_ID } from "./vendorPlaces";

type Schemas = components["schemas"];
type Request = Schemas["Request"];
type Props = {
  document: Document;
  run_id: string;
  me: Me;
  query: ReturnType<typeof useEmails>;
  /** On another page than the invoice's: opens the invoice at this place. */
  onPlace?: (id: string) => void;
};

const STATUS: Partial<Record<Email["state"], string>> = {
  writing: "Mizan is drafting the email. You can go on working while it does.",
  queued: "Mizan is sending the email…",
  sending: "Mizan is sending the email…",
};

export function VendorEmail({ document, run_id, me, query, onPlace = focusOn }: Props) {
  const { data } = query;
  // Not further down: there it would be asked for again when the emails arrive.
  const isUnlinked = useDocumentVendor(document).data?.vendor === null;
  if (data?.about === null && data.ask_first.length + data.emails.length === 0) return null;
  const open = data?.emails.find((email) => email.run_id === run_id && email.state !== "sent");
  const others = data?.emails.filter((email) => email !== open) ?? [];
  const status = open && STATUS[open.state];
  const isUnsettled = others.some(({ state }) => state === "unknown" || STATUS[state]);
  return (
    <GoTo value={onPlace}>
      <Card title="Vendor email">
        <div className="space-y-4">
          {/* Always there, so that a screen reader hears it change. */}
          <p role="status" className={status ? "" : "sr-only"}>
            {status}
          </p>
          {query.isPending && <p>Loading…</p>}
          {query.error && (
            <p className="text-redink">
              <ErrorText error={query.error} />
            </p>
          )}
          {others.map((email) => (
            <Earlier key={email.id} id={document.id} email={email} me={me} />
          ))}
          {isUnsettled && (
            <Notice tone="amber">
              <p>
                An earlier email about this invoice may have been sent. Until that is clear, no other
                one can go out.
              </p>
            </Notice>
          )}
          {data && !open && (
            <Start id={document.id} run_id={run_id} data={data} me={me} isUnlinked={isUnlinked} />
          )}
          {data && open && !status && (
            <Open
              key={open.id}
              id={document.id}
              email={open}
              data={data}
              me={me}
              isUnlinked={isUnlinked}
            />
          )}
        </div>
      </Card>
    </GoTo>
  );
}

function Problem({ error }: { error: Error | null }) {
  return (
    error && (
      <p role="alert" className="text-redink">
        <ErrorText error={error} />
      </p>
    )
  );
}

function CannotWrite({ data }: { data: Emails }) {
  return (
    data.cannot_write && (
      <Notice tone="amber">
        <p>{EMAIL_ERROR[data.cannot_write]}</p>
      </Notice>
    )
  );
}

/** Takes a person to the place on this page where they can go on. */
function focusOn(id: string) {
  (window.document.getElementById(id) ?? window.document.getElementById(VENDOR_ID))?.focus();
}
const GoTo = createContext(focusOn);

function NoAddress({ me }: { me: Me }) {
  const goTo = useContext(GoTo);
  return (
    <Notice tone="amber">
      <p>
        This vendor has no email address.
        {!canEditContacts(me) && " A Finance Manager can add one on the vendor's card."}
      </p>
      {canEditContacts(me) && <Button onClick={() => goTo(ADDRESS_ID)}>Add an address</Button>}
    </Notice>
  );
}

function AskFirst({ data, me, isUnlinked }: { data: Emails; me: Me; isUnlinked: boolean }) {
  const goTo = useContext(GoTo);
  if (data.ask_first.length === 0) return null;
  return (
    <Notice tone="amber">
      <p className="font-medium">
        {data.about ? "The supplier can't solve everything. Ask here too:" : "Ask here first, not the supplier:"}
      </p>
      <ul className="list-disc space-y-1 pl-5">
        {data.ask_first.map((code) => (
          <li key={code}>
            {code === "confirm_vendor" && isUnlinked ? ASK_WHICH_VENDOR : ASK_FIRST[code]}
          </li>
        ))}
      </ul>
      {data.ask_first.includes("confirm_vendor") &&
        (canConfirmVendor(me) ? (
          <Button onClick={() => goTo(isUnlinked ? VENDOR_ID : CONFIRM_ID)}>
            {isUnlinked ? "Go to “Vendor”" : "Go to “Confirm this vendor”"}
          </Button>
        ) : isUnlinked ? (
          <p>The vendor must be linked on this page before an email can go out.</p>
        ) : (
          <p>A Finance Manager must confirm the vendor on this page before an email can go out.</p>
        ))}
    </Notice>
  );
}

// ---- Before ----

function Start(props: {
  id: string;
  run_id: string;
  data: Emails;
  me: Me;
  isUnlinked: boolean;
}) {
  const { id, run_id, data, me, isUnlinked } = props;
  const draft = useDraftEmail(id);
  const [chosen, setChosen] = useState<Request | null>(null);
  const request = chosen ?? data.proposed_request;
  const wasSent = data.emails.some((email) => email.state === "sent");
  if (data.about && data.cannot_write) return <CannotWrite data={data} />;
  return (
    <>
      <AskFirst data={data} me={me} isUnlinked={isUnlinked} />
      {data.about && request && (
        <>
          {!wasSent && (
            <p>
              The supplier can correct or explain this. Mizan drafts the email, and nothing goes out
              before you have read and confirmed it.
            </p>
          )}
          {data.before.length > 0 && (
            <div>
              <p className="font-medium">Before you write</p>
              <ul className="list-disc space-y-1 pl-5">
                {data.before.map((code) => (
                  <li key={code}>{BEFORE[code]}</li>
                ))}
              </ul>
            </div>
          )}
          {data.recipients.length === 0 && !data.ask_first.includes("confirm_vendor") && (
            <NoAddress me={me} />
          )}
          {canWork(me) && (
            <>
              <RequestSelect value={request} onChange={setChosen} />
              <Button
                disabled={draft.isPending}
                onClick={() =>
                  draft.send({
                    run_id,
                    request,
                    contact_id: data.recipients.length === 1 ? data.recipients[0]?.id : null,
                  })
                }
              >
                {wasSent ? "Draft another email" : "Draft an email"}
              </Button>
            </>
          )}
        </>
      )}
      <Problem error={draft.error} />
    </>
  );
}

function RequestSelect(props: { value: Request; onChange: (request: Request) => void }) {
  return (
    <label className="block max-w-xl">
      Request
      <select
        value={props.value}
        onChange={(event) => props.onChange(event.target.value as Request)}
        className={INPUT}
      >
        {Object.entries(REQUEST).map(([code, label]) => (
          <option key={code} value={code}>
            {label}
          </option>
        ))}
      </select>
    </label>
  );
}

// ---- The draft, and the last look ----

type OpenProps = { id: string; email: Email; data: Emails; me: Me };

function Open({ id, email, data, me, isUnlinked }: OpenProps & { isUnlinked: boolean }) {
  const [isEditing, setEditing] = useState(email.state === "draft");
  const [hasMoved, setMoved] = useState(false); // only a click moves the focus, not the loading
  const go = (editing: boolean) => {
    setEditing(editing);
    setMoved(true);
  };
  if (email.state === "unknown") return <Unknown id={id} email={email} me={me} />;
  return (
    <>
      {email.state === "failed" && email.error && (
        <Notice tone="red">
          <p className="font-medium">The email wasn't sent</p>
          <p>{EMAIL_ERROR[email.error]}</p>
        </Notice>
      )}
      <AskFirst data={data} me={me} isUnlinked={isUnlinked} />
      <CannotWrite data={data} />
      {!canWork(me) || data.cannot_write ? (
        <>
          <p>This email hasn't been sent.</p>
          <Preview email={email} />
        </>
      ) : isEditing ? (
        <Edit id={id} email={email} data={data} me={me} focus={hasMoved} onDone={() => go(false)} />
      ) : (
        <LastLook id={id} email={email} focus={hasMoved} onBack={() => go(true)} />
      )}
    </>
  );
}

/** Tells the keyboard and a screen reader where the new step starts. */
function useFocus(focus: boolean) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (focus) heading.current?.focus();
  }, [focus]);
  return heading;
}

function Edit(props: OpenProps & { focus: boolean; onDone: () => void }) {
  const { id, email, data, onDone } = props;
  const change = useChangeEmail(id, email.id);
  const heading = useFocus(props.focus);
  const { recipients } = data;
  const only = recipients.length === 1 ? recipients[0]?.id : undefined;
  const [picked, setPicked] = useState<string | null>(null);
  const [subject, setSubject] = useState(email.subject);
  const [text, setText] = useState(email.text ?? "");
  const [request, setRequest] = useState(email.request);
  const contact = picked ?? email.recipient?.id ?? only ?? "";
  const { version } = email;

  function look() {
    const isSame =
      contact === email.recipient?.id && subject === email.subject && text === email.text;
    if (isSame) onDone();
    else change.send({ version, contact_id: contact, subject, text }, onDone);
  }
  return (
    <form
      className="space-y-4"
      onSubmit={(event) => {
        event.preventDefault();
        look();
      }}
    >
      <h3 ref={heading} tabIndex={-1} className="font-semibold">
        Draft
      </h3>
      <p className="text-note text-mut">
        {email.written_by === "ai"
          ? "Drafted with AI. Check it before you send it."
          : `Standard template used${email.template_because ? `, because ${TEMPLATE_BECAUSE[email.template_because]}` : ""}.`}
      </p>
      <div className="grid gap-4 md:grid-cols-2">
        <div className="min-w-0 space-y-4">
          {recipients.length === 0 ? (
            <NoAddress me={props.me} />
          ) : (
            <label className="block">
              To
              <select
                required
                value={contact}
                onChange={(event) => setPicked(event.target.value)}
                className={INPUT}
              >
                <option value="">Choose an address</option>
                {recipients.map((each) => (
                  <option key={each.id} value={each.id}>
                    {each.email}
                  </option>
                ))}
              </select>
            </label>
          )}
          <RequestSelect value={request} onChange={setRequest} />
          {request !== email.request && (
            <Notice tone="blue">
              <p>The text still has the old request. Writing it again replaces your changes.</p>
              <Button disabled={change.isPending} onClick={() => change.send({ version, request })}>
                Write the text again
              </Button>
            </Notice>
          )}
          <label className="block">
            Subject
            <input
              required
              maxLength={200}
              value={subject}
              onChange={(event) => setSubject(event.target.value)}
              className={INPUT}
            />
          </label>
          <label className="block">
            Text
            <textarea
              required
              rows={8}
              maxLength={5000}
              value={text}
              onChange={(event) => setText(event.target.value)}
              className={INPUT}
            />
          </label>
          <p className="text-note text-mut">
            Mizan adds the greeting, the facts, the reference {email.reference} and your name.
          </p>
        </div>
        {data.about && <Facts about={data.about} />}
      </div>
      <Problem error={change.error} />
      <Button
        type="submit"
        disabled={change.isPending || recipients.length === 0 || request !== email.request}
      >
        Check the email
      </Button>
    </form>
  );
}

function Facts({ about }: { about: Schemas["About"] }) {
  const row = (label: string, value: string) => (
    <div key={label}>
      <dt className="text-note text-mut">{label}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  );
  return (
    <section
      aria-label="The facts of the case"
      className="min-w-0 space-y-3 self-start rounded-control border border-line p-3"
    >
      <h4 className="font-medium">The facts of the case</h4>
      <dl className="space-y-2">
        {row("Invoice", about.invoice)}
        {about.order && row("Purchase order", about.order)}
        {about.receipts.length > 0 && row("Goods receipt", about.receipts.join(", "))}
      </dl>
      {about.problems.map(({ rule, line, topic, item, rows }) => (
        <div key={`${rule} ${line} ${topic}`}>
          <p className="font-medium break-words">
            {line === null ? topic[0]?.toUpperCase() + topic.slice(1) : `Line ${line}`}
            {line !== null && item && `, ${item}`}
          </p>
          <dl className="mt-1 space-y-2">{rows.map(({ label, value }) => row(label, value))}</dl>
        </div>
      ))}
    </section>
  );
}

function Preview({ email }: { email: Email }) {
  const { preview } = email;
  if (!preview) return null;
  return (
    <div className="space-y-2 rounded-control border border-line p-4">
      <p className="break-all">
        <span className="text-mut">To: </span>
        {preview.recipient ?? "nobody yet"}
      </p>
      <p className="break-words">
        <span className="text-mut">Subject: </span>
        {preview.subject}
      </p>
      <p className="border-t border-line pt-3 break-words whitespace-pre-wrap">{preview.body}</p>
    </div>
  );
}

function LastLook(props: { id: string; email: Email; focus: boolean; onBack: () => void }) {
  const { id, email, onBack } = props;
  const send = useSendEmail(id);
  const heading = useFocus(props.focus);
  // Which email the ticks are for: another version needs new ones.
  const [seen, setSeen] = useState("");
  const [another, setAnother] = useState("");
  const sha256 = email.preview?.sha256 ?? "";
  const numbers = email.state === "draft" ? email.numbers_not_in_case : [];
  const isReady =
    sha256 !== "" &&
    !email.cannot_send &&
    !email.settle_first &&
    (numbers.length === 0 || seen === sha256) &&
    (!email.sent_before || another === sha256);
  const tick = (label: string, value: string, set: (value: string) => void) => (
    <label>
      <input
        type="checkbox"
        checked={value === sha256}
        onChange={(event) => set(event.target.checked ? sha256 : "")}
      />
      {label}
    </label>
  );
  return (
    <>
      <h3 ref={heading} tabIndex={-1} className="font-semibold break-words">
        Send this email to {email.preview?.recipient ?? "nobody yet"}?
      </h3>
      <Preview email={email} />
      {numbers.length > 0 && (
        <Notice tone="amber">
          <p>These aren't in the case: {numbers.join(", ")}. Are they right?</p>
          {tick("I have checked them", seen, setSeen)}
        </Notice>
      )}
      {email.sent_before && (
        <Notice tone="amber">
          <p>An email about this invoice was sent already.</p>
          {tick("Send another one", another, setAnother)}
        </Notice>
      )}
      {email.settle_first && (
        <Notice tone="amber">
          <p>First say whether the earlier email about this invoice was sent.</p>
        </Notice>
      )}
      {email.cannot_send && (
        <Notice tone="amber">
          <p className="font-medium">It can't be sent now</p>
          <p>{EMAIL_ERROR[email.cannot_send]}</p>
        </Notice>
      )}
      <Problem error={send.error} />
      <div className="flex flex-wrap gap-2">
        <Button
          disabled={!isReady || send.isPending}
          onClick={() =>
            send.send({
              email,
              numbers_seen: numbers.length > 0 && seen === sha256,
              send_another: email.sent_before && another === sha256,
            })
          }
        >
          {email.state === "failed" ? "Send again" : "Send now"}
        </Button>
        <Button disabled={send.isPending} onClick={onBack}>
          Change the email
        </Button>
      </div>
    </>
  );
}

// ---- After ----

function Unknown({ id, email, me }: { id: string; email: Email; me: Me }) {
  const settle = useSettleEmail(id, email);
  return (
    <Notice tone="amber">
      <p className="font-medium">We don't know whether this email was sent</p>
      <p>
        {email.error && EMAIL_ERROR[email.error]} Mizan never sends it again by itself. Look in the
        Sent folder of the connected Google account, and search for{" "}
        <strong>{email.reference}</strong>.
      </p>
      {canWork(me) && (
        <div className="flex flex-wrap gap-2">
          <Button disabled={settle.isPending} onClick={() => settle.send(true)}>
            It was sent
          </Button>
          <Button disabled={settle.isPending} onClick={() => settle.send(false)}>
            It wasn't sent
          </Button>
        </div>
      )}
      <Problem error={settle.error} />
    </Notice>
  );
}

/** One that was sent, or is about an older result. */
function Earlier({ id, email, me }: { id: string; email: Email; me: Me }) {
  if (email.state === "unknown") return <Unknown id={id} email={email} me={me} />;
  const { state, sent_at, sent_by, preview, reference } = email;
  return (
    <div className="space-y-2">
      {state === "sent" && sent_at ? (
        <Notice tone="green">
          <p className="font-medium break-words">Sent to {preview?.recipient}</p>
          <p>
            On {moment(sent_at)}, by {sent_by}. Reference: {reference}
          </p>
        </Notice>
      ) : (
        <p>
          {STATUS[state] ?? "An email about an older result wasn't sent."} Reference: {reference}
        </p>
      )}
      <details>
        <summary className="cursor-pointer font-medium">Show this email</summary>
        <div className="mt-2">
          <Preview email={email} />
        </div>
      </details>
    </div>
  );
}
