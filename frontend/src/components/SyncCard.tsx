/** How far the last decision is on its way into the tracker. The decision counts either way. */
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { canWork, useResolveSync, useRetrySync } from "../documents";
import { moment } from "../format";
import { SYNC, SYNC_REASON } from "../words";
import { ErrorText } from "./states";
import { Button, Card, Notice, Table, Td, Th } from "./ui";

type Sync = components["schemas"]["SyncOut"];

const CAN_RETRY = ["failed", "paused", "needs_reconnect"];

export function SyncCard({ sync, id, me }: { sync: Sync; id: string; me: Me }) {
  const retry = useRetrySync(id);
  const resolve = useResolveSync(id);
  const { label, tone } = SYNC[sync.status];
  const isBusy = retry.isPending || resolve.isPending;
  const error = retry.error ?? resolve.error;
  const choose = (choice: components["schemas"]["Choice"]) =>
    resolve.send({ choice, attempt: sync.attempt });
  const why = sync.reason && SYNC_REASON[sync.reason];
  return (
    <Card title="Tracker">
      <div className="space-y-3">
        <Notice tone={tone}>
          <p role="status" className="font-medium">
            {label}
          </p>
          {sync.written_at && sync.status === "written" && <p>On {moment(sync.written_at)}.</p>}
          {why && <p>{why}</p>}
          {sync.status === "queued" && sync.reason && <p>Mizan is trying again by itself.</p>}
        </Notice>
        {sync.status === "conflict" && (
          <Table
            label="Changed in the tracker"
            head={
              <>
                <Th>Column</Th>
                <Th>In the tracker</Th>
                <Th>From Mizan</Th>
              </>
            }
          >
            {sync.conflicts.map(({ column, in_tracker, from_mizan }) => (
              <tr key={column}>
                <Td>{column}</Td>
                <Td>{in_tracker || "Empty"}</Td>
                <Td>{from_mizan}</Td>
              </tr>
            ))}
          </Table>
        )}
        {error && (
          <p role="alert" className="text-red-800">
            <ErrorText error={error} />
          </p>
        )}
        {canWork(me) && (
          <div className="flex flex-wrap gap-2">
            {CAN_RETRY.includes(sync.status) && (
              <Button disabled={isBusy} onClick={() => retry.send()}>
                Retry
              </Button>
            )}
            {sync.status === "conflict" && (
              <>
                <Button disabled={isBusy} onClick={() => choose("keep_tracker")}>
                  Keep the tracker's value
                </Button>
                <Button disabled={isBusy} onClick={() => choose("use_mizan")}>
                  Use Mizan's value
                </Button>
              </>
            )}
            {sync.status === "row_missing" && (
              <>
                <Button disabled={isBusy} onClick={() => choose("leave_out")}>
                  Leave it out
                </Button>
                <Button disabled={isBusy} onClick={() => choose("add_again")}>
                  Add it again
                </Button>
              </>
            )}
          </div>
        )}
      </div>
    </Card>
  );
}
