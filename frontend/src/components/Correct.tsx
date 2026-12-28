/** One value of a document: why it needs a check, what a person did to it, and the buttons for that. */
import { createContext, useContext, useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import {
  canSkipReceipt,
  canWork,
  useCorrect,
  type Change,
  type Document,
} from "../documents";
import { moment, shownAs } from "../format";
import { CORRECTED, fieldWords, inOrder, problemWords } from "../words";
import { ErrorText } from "./states";
import { Badge, Button, INPUT, LINK, Notice } from "./ui";

type Schemas = components["schemas"];
type Value = Schemas["ValueOut"];
type Row = Pick<Schemas["LineOut"], "kind" | "position">;
export type Place = { name: string; row?: Row };

const keyOf = ({ name, row }: Place) => (row ? `${row.kind}.${row.position}.${name}` : name);
const placeWords = (name: string, row?: { kind: Row["kind"]; position: number }) => {
  const { label } = fieldWords(name);
  return row ? `${label}, ${row.kind === "charge" ? "charge" : "row"} ${row.position}` : label;
};

/** The one open editor. It is kept here, above the values, so a reload can't lose typed text. */
type Draft = {
  key: string;
  version: number; // of the document as it was when the person last looked at it
  text: string;
  reason: string;
  isAbsent: boolean; // it isn't printed
  missing: string | null;
};
type Shared = {
  document: Document;
  me: Me;
  draft: Draft | null;
  setDraft: (draft: Draft | null) => void;
  correct: ReturnType<typeof useCorrect>;
  sentKey: string | null;
  send: (key: string, change: Change, version: number) => void;
  toCheck: string[];
};
const Context = createContext<Shared | null>(null);

/** Every value that needs a check, in the order of the page. */
function placesToCheck({ fields, lines }: Document) {
  const inRow = (kind: Row["kind"]) =>
    lines
      .filter((row) => row.kind === kind)
      .flatMap((row) =>
        inOrder(Object.keys(row.cells))
          .filter((name) => row.cells[name]!.needs_check)
          .map((name) => keyOf({ name, row })),
      );
  const header = fields.filter((field) => field.needs_check).map(({ name }) => name);
  return [...header, ...inRow("line"), ...inRow("charge")];
}

export function Corrections({
  document,
  me,
  children,
}: {
  document: Document;
  me: Me;
  children: ReactNode;
}) {
  const [draft, setDraft] = useState<Draft | null>(null);
  const [sentKey, setSentKey] = useState<string | null>(null);
  const correct = useCorrect(document.id);

  function send(key: string, change: Change, version: number) {
    setSentKey(key);
    correct.send(
      { version, changes: [change] },
      () => {
        setDraft(null);
        focusOn(key); // its button is gone, and the keyboard's place with it
      },
      // The person sees the new state now, so the next save is about that one.
      (newest) => setDraft(draft && { ...draft, version: newest }),
    );
  }

  const toCheck = placesToCheck(document);
  return (
    <Context value={{ document, me, draft, setDraft, correct, sentKey, send, toCheck }}>
      {children}
    </Context>
  );
}

function useShared() {
  const shared = useContext(Context);
  if (!shared) throw new Error("Only inside Corrections");
  return shared;
}

export const useIsEditing = (names: string[]) => names.includes(useShared().draft?.key ?? "");

function focusOn(key: string) {
  window.document.querySelector<HTMLElement>(`[data-field="${key}"]`)?.focus();
}

/** How many values are left, and the way to the next one. */
export function ToCheck() {
  const { toCheck } = useShared();
  const [last, setLast] = useState(-1);
  if (toCheck.length === 0) return null;
  function goOn() {
    const next = last + 1 < toCheck.length ? last + 1 : 0;
    setLast(next);
    focusOn(toCheck[next]!);
  }
  return (
    <Notice tone="amber">
      <p>
        {toCheck.length === 1 ? "1 value still needs" : `${toCheck.length} values still need`}{" "}
        checking against the page. Until then this can't count as matched.
      </p>
      <Button look="small" onClick={goOn}>
        Go to the next one
      </Button>
    </Notice>
  );
}

const ALWAYS_PRINTED = ["document_number", "document_date", "grand_total"];
const FOCUS = "scroll-mt-4 rounded outline-offset-4 focus:outline-2 focus:outline-blue-700";

export function Checked({
  place,
  value,
  currency,
  children,
}: {
  place: Place;
  value: Value;
  currency: string | null;
  children?: ReactNode;
}) {
  const { document, me, draft, setDraft, correct, sentKey, send, toCheck } = useShared();
  const { name, row } = place;
  const key = keyOf(place);
  const label = placeWords(name, row);
  const { correction, needs_check, confidence } = value;
  const isOpen = draft?.key === key;
  const isOff = correct.isPending || draft !== null; // one editor at a time
  const mayChange = canWork(me) && !document.type_mismatch;

  const needsManager =
    name === "goods_or_service" && document.doc_type === "purchase_order" && !canSkipReceipt(me);
  // These two aren't critical, but an unsure one isn't used either.
  const isUnsure =
    ["item_code", "goods_or_service"].includes(name) &&
    ["plausible", "low"].includes(confidence);
  const canConfirm =
    value.value !== null &&
    (needs_check || isUnsure) &&
    !(needsManager && value.value === "service");
  const canBeAbsent = !row && !ALWAYS_PRINTED.includes(name);

  const change = (rest: Pick<Change, "action"> & Partial<Change>): Change => ({
    name,
    line: row ? { kind: row.kind, position: row.position } : null,
    value: null,
    reason: null,
    ...rest,
  });
  const sendNow = (action: Change["action"]) => send(key, change({ action }), document.version);
  const isLast = sentKey === key && !correct.isPending && !isOpen;
  const next = toCheck.find((each) => each !== key);

  return (
    <div data-field={key} tabIndex={-1} className={FOCUS}>
      {children}
      {needs_check ? (
        <p className="mt-1 rounded bg-amber-100 px-2 py-1 text-sm text-amber-950">
          {row ? `Check ${label}` : "Check this"}: {problemWords(value.problem)}
        </p>
      ) : (
        ["plausible", "low", "missing"].includes(confidence) && (
          <p className="text-sm text-slate-600">{problemWords(value.problem)}</p>
        )
      )}
      {correction && <History name={name} correction={correction} value={value} currency={currency} />}
      {mayChange && !isOpen && (
        <div className="mt-2 flex flex-wrap gap-2">
          {canConfirm && (
            <Button
              look="small"
              disabled={isOff}
              aria-label={`Confirm ${label}`}
              onClick={() => sendNow("confirm")}
            >
              Confirm
            </Button>
          )}
          {needs_check && value.value === null && canBeAbsent && (
            <Button
              look="small"
              disabled={isOff}
              aria-label={`Not printed: ${label}`}
              onClick={() => sendNow("not_printed")}
            >
              Not printed
            </Button>
          )}
          <Button
            look="small"
            disabled={isOff}
            aria-label={`Correct ${label}`}
            onClick={() =>
              setDraft({
                key,
                version: document.version,
                text: value.value === "service" && needsManager ? "" : (value.value ?? ""),
                reason: "",
                isAbsent: false,
                missing: null,
              })
            }
          >
            Correct
          </Button>
        </div>
      )}
      {mayChange && isOpen && draft && (
        <Editor
          {...{ draft, setDraft, label, canBeAbsent, needsManager }}
          name={name}
          isSending={correct.isPending}
          onSave={() => {
            const text = draft.text.trim();
            const reason = draft.reason.trim();
            const missing =
              !text && !draft.isAbsent ? "Write the value first" : reason ? null : "Write a reason first";
            setDraft({ ...draft, missing });
            if (missing) return;
            const rest = draft.isAbsent
              ? { action: "not_printed" as const, reason }
              : { action: "correct" as const, value: text, reason };
            send(key, change(rest), draft.version);
          }}
        />
      )}
      {sentKey === key && <Problem error={correct.error} />}
      {isLast && !correct.error && next && (
        <button type="button" className={`mt-2 text-sm ${LINK}`} onClick={() => focusOn(next)}>
          Next value to check
        </button>
      )}
    </div>
  );
}

function History({
  name,
  correction,
  value,
  currency,
}: {
  name: string;
  correction: Schemas["CorrectionOut"];
  value: Value;
  currency: string | null;
}) {
  const { action, read_value, found_on_page, reason, by, at } = correction;
  const before = shownAs(name, { value: read_value, raw_text: value.raw_text }, currency);
  return (
    <div className="mt-1 space-y-1 text-sm text-slate-600">
      <p className="flex flex-wrap gap-2">
        <Badge {...CORRECTED[action]} />
        {found_on_page === false && (
          <Badge label="From a person, not found in the page's text" tone="amber" />
        )}
      </p>
      {action !== "confirm" && <p className="break-words">Read before: {before}</p>}
      <p>
        {by}, {moment(at)}
      </p>
      {reason && <p className="break-words whitespace-pre-wrap">Reason: {reason}</p>}
    </div>
  );
}

function Editor(props: {
  draft: Draft;
  setDraft: (draft: Draft | null) => void;
  name: string;
  label: string;
  canBeAbsent: boolean;
  needsManager: boolean;
  isSending: boolean;
  onSave: () => void;
}) {
  const { draft, setDraft, name, label } = props;
  const { kind } = fieldWords(name);
  const isNumber = ["money", "quantity", "rate"].includes(kind);
  const common = {
    value: draft.text,
    disabled: draft.isAbsent,
    autoFocus: true, // the person has just asked for it
    className: INPUT,
  };
  const write = (text: string) => setDraft({ ...draft, text });
  return (
    <form
      className="mt-2 max-w-md space-y-3"
      onSubmit={(event) => {
        event.preventDefault();
        props.onSave();
      }}
    >
      <label className="block">
        {label}
        {name === "goods_or_service" ? (
          <select {...common} onChange={(event) => write(event.target.value)}>
            <option value="">Choose…</option>
            <option value="goods">Goods</option>
            {!props.needsManager && <option value="service">Service</option>}
          </select>
        ) : (
          <input
            {...common}
            type={kind === "date" ? "date" : "text"}
            inputMode={isNumber ? "decimal" : undefined}
            maxLength={1000}
            onChange={(event) => write(event.target.value)}
          />
        )}
      </label>
      {props.needsManager && (
        <p className="text-sm">
          Only a Finance Manager can say that this is a service, because then no goods receipt is
          needed.
        </p>
      )}
      {props.canBeAbsent && (
        <label className="flex items-center gap-2">
          <input
            type="checkbox"
            checked={draft.isAbsent}
            onChange={(event) => setDraft({ ...draft, isAbsent: event.target.checked })}
          />
          It isn't printed on this document
        </label>
      )}
      <label className="block">
        Reason (required)
        <input
          value={draft.reason}
          maxLength={1000}
          onChange={(event) => setDraft({ ...draft, reason: event.target.value })}
          className={INPUT}
        />
      </label>
      {draft.missing && (
        <p role="alert" className="text-red-800">
          {draft.missing}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" look="small" disabled={props.isSending}>
          Save
        </Button>
        <Button look="small" disabled={props.isSending} onClick={() => setDraft(null)}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function Problem({ error }: { error: Error | null }) {
  if (!error) return null;
  const isNewer = error instanceof ApiError && error.code === "document_changed";
  const problems = error instanceof ApiError ? (error.details ?? []) : [];
  return (
    <div className="mt-2">
      <Notice tone={isNewer ? "amber" : "red"}>
        <p role="alert">
          {isNewer ? (
            "This changed while you were editing. Nothing was saved. This is how it is now, so look at it before you save again."
          ) : problems.length > 0 ? (
            problems.map(({ problem }) => problemWords(problem)).join(" ")
          ) : (
            <ErrorText error={error} />
          )}
        </p>
      </Notice>
    </div>
  );
}
