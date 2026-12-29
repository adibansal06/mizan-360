/** Choosing the tracker, confirming what Mizan adds to it, and linking its rows. */
import { useState } from "react";
import {
  useLinkRows,
  useLook,
  usePickSpreadsheet,
  usePrepare,
  useSendMissing,
  useTracker,
  type Look,
} from "../integrations";
import { PickerFailed } from "../picker";
import type { components } from "../api/schema";
import { ErrorText, Loaded } from "./states";
import { Badge, Button, Card, INPUT, Notice } from "./ui";

type Tracker = components["schemas"]["TrackerOut"];

export function TrackerCard({ canUseGoogle }: { canUseGoogle: boolean }) {
  return (
    <Card title="Tracker">
      <Loaded query={useTracker()}>
        {(tracker) => <TrackerState tracker={tracker} canUseGoogle={canUseGoogle} />}
      </Loaded>
    </Card>
  );
}

function TrackerState({
  tracker,
  canUseGoogle,
}: {
  tracker: Tracker | null;
  canUseGoogle: boolean;
}) {
  const pick = usePickSpreadsheet();
  const look = useLook();
  const prepare = usePrepare();
  const link = useLinkRows();
  const sendMissing = useSendMissing();
  const all = [pick, look, prepare, link, sendMissing];
  const isBusy = all.some((each) => each.isPending);
  const error = all.map((each) => each.error).find((each) => each !== null);
  const isPaused = tracker?.state === "paused";

  function start(spreadsheet_id: string, sheet_id: number | null) {
    for (const each of all) each.reset();
    look.mutate({ spreadsheet_id, sheet_id });
  }
  function choose() {
    for (const each of all) each.reset();
    pick.mutate(undefined, { onSuccess: (id) => id && look.mutate({ spreadsheet_id: id }) });
  }

  return (
    <div className="space-y-3">
      {tracker ? (
        <p className="flex flex-wrap items-center gap-2">
          <Badge
            label={isPaused ? "Paused" : "In use"}
            tone={isPaused ? "red" : "green"}
          />
          <span className="break-words">
            {tracker.name}, tab {tracker.tab}
          </span>
        </p>
      ) : (
        <p>
          No tracker is chosen. Choose the Google Sheet where you follow up invoices, and Mizan
          writes each decision into it.
        </p>
      )}
      {isPaused && !look.data && (
        <Notice tone="red">
          <p>
            The tracker's first row has changed, so Mizan writes nothing. Look at it again and
            confirm.
          </p>
        </Notice>
      )}
      {!canUseGoogle && <p>Connect Google first.</p>}
      {error && (
        <p role="alert" className="text-red-800">
          {error instanceof PickerFailed ? (
            "Google's file picker didn't open. Check your connection or ad blocker, then try again"
          ) : (
            <ErrorText error={error} />
          )}
        </p>
      )}
      {look.data && !prepare.isSuccess && (
        <Confirm
          key={look.data.fingerprint}
          look={look.data}
          isBusy={isBusy}
          onTab={(sheet_id) => start(look.data.spreadsheet_id, sheet_id)}
          onAgain={() => start(look.data.spreadsheet_id, look.data.sheet_id)}
          onConfirm={(sheet_id, fingerprint) =>
            prepare.mutate({ spreadsheet_id: look.data.spreadsheet_id, sheet_id, fingerprint })
          }
          onCancel={() => look.reset()}
        />
      )}
      {link.data && <Counts counts={link.data} />}
      {sendMissing.data && (
        <Notice tone="green">
          <p role="status">
            {sendMissing.data.queued} decisions are on their way. Each invoice's result page shows
            when it is written.
          </p>
        </Notice>
      )}
      {tracker && tracker.missing_decisions > 0 && !sendMissing.data && (
        <p>{tracker.missing_decisions} decisions aren't in the tracker.</p>
      )}
      {canUseGoogle && (
        <div className="flex flex-wrap gap-2">
          {tracker && !isPaused && (
            <Button disabled={isBusy} onClick={() => link.mutate()}>
              Link the rows
            </Button>
          )}
          {tracker && !isPaused && tracker.missing_decisions > 0 && (
            <Button disabled={isBusy} onClick={() => sendMissing.mutate()}>
              Send the missing decisions
            </Button>
          )}
          {tracker && isPaused && (
            <Button
              look="main"
              disabled={isBusy}
              onClick={() => start(tracker.spreadsheet_id, tracker.sheet_id)}
            >
              Look at it again
            </Button>
          )}
          <Button look={tracker ? "plain" : "main"} disabled={isBusy} onClick={choose}>
            {tracker ? "Choose it again, or another one" : "Choose the tracker"}
          </Button>
        </div>
      )}
    </div>
  );
}

function Confirm(props: {
  look: Look;
  isBusy: boolean;
  onTab: (sheet_id: number) => void;
  onAgain: () => void;
  onConfirm: (sheet_id: number, fingerprint: string) => void;
  onCancel: () => void;
}) {
  const { look, isBusy } = props;
  const [tab, setTab] = useState("");
  const { sheet_id, fingerprint } = look;
  if (sheet_id === null || fingerprint === null) {
    const chosen = look.tabs.find((each) => String(each.sheet_id) === tab);
    return (
      <div className="max-w-xl space-y-3 rounded-lg border border-slate-300 p-3">
        <label className="block">
          Which tab of {look.name} is the tracker?
          <select value={tab} onChange={(event) => setTab(event.target.value)} className={INPUT}>
            <option value="">Choose</option>
            {look.tabs.map((each) => (
              <option key={each.sheet_id} value={each.sheet_id}>
                {each.title}
              </option>
            ))}
          </select>
        </label>
        <Button
          look="main"
          disabled={isBusy || !chosen}
          onClick={() => chosen && props.onTab(chosen.sheet_id)}
        >
          Look at this tab
        </Button>
      </div>
    );
  }
  const problems = [
    look.missing.length > 0 && `These headers are missing: ${look.missing.join(", ")}.`,
    look.repeated.length > 0 && `These headers stand there twice: ${look.repeated.join(", ")}.`,
    look.unnamed.length > 0 && `These columns have no header: ${look.unnamed.join(", ")}.`,
  ].filter((each) => each !== false);
  return (
    <div className="max-w-xl space-y-3 rounded-lg border border-slate-300 p-3">
      <p className="font-medium break-words">
        {look.name}, tab {look.tab}
      </p>
      {problems.length > 0 ? (
        <>
          {problems.map((each) => (
            <p key={each}>{each}</p>
          ))}
          <p>Nothing was written. Change the first row of the sheet, then look again.</p>
        </>
      ) : (
        <>
          {look.will_add.length > 0 ? (
            <p>Mizan will add these columns on the right: {look.will_add.join(", ")}.</p>
          ) : (
            <p>All of Mizan's columns are there already.</p>
          )}
          <p>
            The column mizan_case_id is hidden. It lets Mizan find a row again after you sort or
            move it. After a decision Mizan writes only Status, Resolution, Decided by and Decided
            at.
          </p>
        </>
      )}
      <div className="flex flex-wrap gap-2">
        {problems.length > 0 ? (
          <Button look="main" disabled={isBusy} onClick={props.onAgain}>
            Look again
          </Button>
        ) : (
          <Button
            look="main"
            disabled={isBusy}
            onClick={() => props.onConfirm(sheet_id, fingerprint)}
          >
            Confirm
          </Button>
        )}
        <Button onClick={props.onCancel}>Cancel</Button>
      </div>
    </div>
  );
}

function Counts({ counts }: { counts: components["schemas"]["LinkOut"] }) {
  const more = counts.unclear > counts.unclear_rows.length ? " and others" : "";
  return (
    <Notice tone={counts.unclear > 0 ? "amber" : "green"}>
      <p role="status">
        {counts.read} rows read: {counts.linked} linked ({counts.newly_linked} new),{" "}
        {counts.not_found} not found in Mizan, {counts.unclear} unclear.
      </p>
      {counts.unclear > 0 && (
        <p>
          Not linked, because more than one invoice or row fits, the order differs, or the hidden
          key was copied or stands beside another invoice: row {counts.unclear_rows.join(", ")}
          {more}.
        </p>
      )}
    </Notice>
  );
}
