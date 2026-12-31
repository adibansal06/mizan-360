/** Settings, "Matching limits": what is in force, and a new version of it. */
import { useState } from "react";
import { ApiError } from "../api/client";
import type { components } from "../api/schema";
import { ErrorText, Loaded } from "../components/states";
import { Button, Card, HINT, INPUT, Notice, NOTE, Points, Problem, ROWS } from "../components/ui";
import { shortDay } from "../format";
import { isSame, NAMES, RULES, useLimits, useSaveLimits, wrongWith, type Name } from "../limits";

type Schemas = components["schemas"];
type InForce = Schemas["LimitsOut"];
type Field = { name: Name; label: string; unit: string; hint: string };

const CARDS: { title: string; note?: string; fields: Field[] }[] = [
  {
    title: "Price",
    note: "Both must hold.",
    fields: [
      { name: "price_pct", label: "Difference in percent", unit: "%", hint: "Of the order price, 0 to 10" },
      { name: "price_abs", label: "Difference in rupees", unit: "₹ a unit", hint: "For each unit" },
    ],
  },
  {
    title: "Quantity",
    fields: [
      {
        name: "qty_tol",
        label: "Billed above accepted",
        unit: "units",
        hint: "More than 0 needs a reason and a second confirmation",
      },
    ],
  },
  {
    title: "Rounding",
    fields: [
      { name: "line_abs", label: "On one line", unit: "₹", hint: "Quantity times price, 0 to 10" },
      { name: "total_abs", label: "On the total", unit: "₹", hint: "Lines plus tax, 0 to 10" },
    ],
  },
  {
    title: "Possible duplicates",
    note: "Same vendor and close amount and date, with the same order or a similar number.",
    fields: [
      { name: "dup_amount_pct", label: "Amounts within", unit: "%", hint: "Of the invoice total, 0 to 10" },
      { name: "dup_days", label: "Dates within", unit: "days", hint: "Between the invoices, 0 to 365" },
    ],
  },
];

const invoices = (count: number) => (count === 1 ? "1 open invoice" : `${count} open invoices`);

export function MatchingLimits() {
  const limits = useLimits();
  const save = useSaveLimits();
  const isLate = save.error instanceof ApiError && save.error.code === "limits_changed";
  return (
    <Loaded query={limits}>
      {(inForce) => (
        <div className="space-y-5.5">
          <InForceNow limits={inForce} />
          <div role="status">
            {save.data && (
              <Notice tone="green">
                <p>
                  Version {save.data.version} is in force.{" "}
                  {save.data.checked_again === 0
                    ? "No invoice was open."
                    : `${invoices(save.data.checked_again)} ${save.data.checked_again === 1 ? "is" : "are"} being checked again.`}
                </p>
              </Notice>
            )}
            {isLate && (
              <Notice tone="amber">
                <p>
                  Somebody else has changed the limits in the meantime. Nothing of yours was saved.
                  These are the limits in force now.
                </p>
              </Notice>
            )}
          </div>
          {/* A newer version starts the form again, so nobody saves over values they never saw. */}
          <Form
            key={inForce.version}
            inForce={inForce}
            isSaving={save.isPending}
            error={isLate ? null : save.error}
            onSave={(body) => save.mutate(body)}
          />
        </div>
      )}
    </Loaded>
  );
}

function InForceNow({ limits: { version, changed_by, since, reason } }: { limits: InForce }) {
  return (
    <div className={`space-y-1 break-words ${NOTE}`}>
      <p>
        How much an invoice may differ before Mizan stops it. Version {version}
        {changed_by === null && ", the standard limits"}, in force since {shortDay(since)}
        {changed_by !== null && `, changed by ${changed_by}`}.
      </p>
      {reason && <p>Reason: {reason}</p>}
    </div>
  );
}

function Form(props: {
  inForce: InForce;
  isSaving: boolean;
  error: Error | null;
  onSave: (body: Schemas["LimitsIn"]) => void;
}) {
  const { inForce, isSaving, error, onSave } = props;
  const [typed, setTyped] = useState(inForce.limits);
  const [reason, setReason] = useState("");
  const [wasReviewed, setReviewed] = useState(false);
  const [isAsking, setAsking] = useState(false);
  const [isConfirmed, setConfirmed] = useState(false);

  const wrong = NAMES.filter((name) => wrongWith(name, typed[name]));
  const changed = NAMES.filter((name) => !isSame(typed[name], inForce.limits[name]));
  const problem = wrong.length
    ? "Look at the marked fields first."
    : changed.length === 0
      ? "Nothing has changed yet."
      : !reason.trim()
        ? "Write a reason first."
        : null;
  const needsMore = !wrong.length && !isSame(typed.qty_tol, "0");

  const field = ({ name, label, unit, hint }: Field) => {
    const problem = wasReviewed ? wrongWith(name, typed[name]) : null;
    return (
      <div key={name}>
        <label htmlFor={name} className="text-note font-semibold">
          {label}
        </label>
        <div className="mt-1.5 flex items-center gap-2">
          <div className="w-27.5">
            <input
              id={name}
              inputMode={name === "dup_days" ? "numeric" : "decimal"}
              autoComplete="off"
              value={typed[name]}
              disabled={isAsking}
              maxLength={20}
              aria-invalid={problem !== null}
              aria-describedby={`${name}-unit ${name}-hint`}
              onChange={(event) => setTyped({ ...typed, [name]: event.target.value })}
              className={`${INPUT} mt-0! text-right tabular-nums`}
            />
          </div>
          <span id={`${name}-unit`}>{unit}</span>
        </div>
        <p id={`${name}-hint`} className={problem ? "mt-1 text-note text-redink" : HINT}>
          {problem ?? hint}
        </p>
      </div>
    );
  };

  return (
    <div className="grid items-start gap-5.5 xl:grid-cols-[minmax(0,2.1fr)_minmax(0,1fr)]">
      <div className="space-y-5.5">
        {CARDS.map(({ title, note, fields }) => (
          <Card key={title} title={title}>
            {note && <p className={`-mt-2 mb-3 ${NOTE}`}>{note}</p>}
            <div className="grid gap-4 md:grid-cols-2">{fields.map(field)}</div>
          </Card>
        ))}
      </div>
      <div className="space-y-5.5">
        <Card title={`Save as version ${inForce.version + 1}`}>
          <div className="space-y-3">
            <p>
              Decided invoices never change. Nobody can decide on a result with old limits, so{" "}
              {inForce.open_invoices === 0
                ? "open invoices are checked again. There are none now."
                : `the ${invoices(inForce.open_invoices)} ${inForce.open_invoices === 1 ? "is" : "are"} checked again.`}
            </p>
            {isAsking ? (
              <>
                <ul className={ROWS}>
                  {changed.map((name) => {
                    const { label, show } = RULES[name];
                    return (
                      <li key={name} className="py-2.5 first:pt-0">
                        <p className={NOTE}>{label}</p>
                        <p>
                          {show(inForce.limits[name])} becomes{" "}
                          <strong>{show(typed[name].trim())}</strong>
                        </p>
                      </li>
                    );
                  })}
                </ul>
                <p className="break-words whitespace-pre-wrap">Reason: {reason.trim()}</p>
                {needsMore && (
                  <Notice tone="amber">
                    <label>
                      <input
                        type="checkbox"
                        checked={isConfirmed}
                        onChange={(event) => setConfirmed(event.target.checked)}
                      />
                      Yes, vendors may bill up to {quantityWords(typed.qty_tol)} more than were
                      accepted, on every line
                    </label>
                  </Notice>
                )}
                {error && (
                  <Problem>
                    <ErrorText error={error} />
                  </Problem>
                )}
                <div className="flex flex-wrap gap-2">
                  <Button
                    look="main"
                    disabled={isSaving || (needsMore && !isConfirmed)}
                    onClick={() =>
                      onSave({
                        version: inForce.version,
                        limits: typed,
                        reason: reason.trim(),
                        quantity_confirmed: needsMore && isConfirmed,
                      })
                    }
                  >
                    Save the new limits
                  </Button>
                  <Button
                    disabled={isSaving}
                    onClick={() => {
                      setAsking(false);
                      setConfirmed(false);
                    }}
                  >
                    Change something
                  </Button>
                </div>
              </>
            ) : (
              <>
                <label className="block">
                  Why do you change this?
                  <textarea
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                    maxLength={1000}
                    rows={3}
                    className={INPUT}
                  />
                </label>
                {wasReviewed && problem && <Problem>{problem}</Problem>}
                <Button
                  look="main"
                  wide
                  onClick={() => {
                    setReviewed(true);
                    setAsking(problem === null);
                  }}
                >
                  Review the change
                </Button>
                <p className={NOTE}>You see old and new values before anything is saved.</p>
              </>
            )}
          </div>
        </Card>
        <Card title="Always on">
          <p className={`-mt-2 mb-3 ${NOTE}`}>Nobody can switch these off.</p>
          <Points
            items={[
              "Same invoice number twice",
              "Vendor must be confirmed",
              "Uncertain values stop an invoice",
            ]}
          />
        </Card>
      </div>
    </div>
  );
}

const quantityWords = (typed: string) =>
  isSame(typed, "1") ? "1 unit" : `${RULES.qty_tol.show(typed.trim())} units`;
