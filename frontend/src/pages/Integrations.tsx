/** The connection to Google. Only for the admin. */
import { useState } from "react";
import { useSearchParams } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { TrackerCard } from "../components/TrackerCard";
import { ErrorText, Loaded } from "../components/states";
import { Badge, Button, Card, Notice, Page } from "../components/ui";
import { moment } from "../format";
import { canConnect, useConnectGoogle, useDisconnectGoogle, useGoogle } from "../integrations";
import { CONNECTED, CONNECTION, PERMISSION } from "../words";

type Google = components["schemas"]["GoogleOut"];

export function Integrations({ me }: { me: Me }) {
  if (!canConnect(me)) {
    return (
      <Page title="Integrations">
        <Card>
          <p>Only an admin can connect Mizan with other services.</p>
        </Card>
      </Page>
    );
  }
  return (
    <Page title="Integrations">
      <CameBack />
      <Connection />
    </Page>
  );
}

/** What Google's page ended with. The address holds only a fixed word of ours. */
function CameBack() {
  const [query] = useSearchParams();
  const words = CONNECTED[query.get("google") ?? ""];
  if (!words) return null;
  const missing = (query.get("missing") ?? "")
    .split(",")
    .map((name) => PERMISSION[name])
    .filter(Boolean);
  return (
    <Notice tone={words.tone}>
      <p role="status">{words.label}</p>
      {missing.length > 0 && <p>Missing: {missing.join(", ")}.</p>}
    </Notice>
  );
}

function Connection() {
  const query = useGoogle();
  return (
    <>
      <Card title="Google">
        <Loaded query={query}>{(google) => <GoogleState google={google} />}</Loaded>
      </Card>
      {query.data && (query.data.set_up || query.data.state !== "not_connected") && (
        <TrackerCard canUseGoogle={query.data.set_up && query.data.state === "connected"} />
      )}
    </>
  );
}

function GoogleState({ google }: { google: Google }) {
  const connect = useConnectGoogle();
  const disconnect = useDisconnectGoogle();
  const [isAsking, setAsking] = useState(false);
  const isBusy = connect.isPending || connect.isSuccess || disconnect.isPending;
  const isConnected = google.state !== "not_connected";
  const mustConnect = google.state === "needs_reconnect" || google.ends_soon;
  return (
    <div className="space-y-3">
      <p className="flex flex-wrap items-center gap-2">
        <Badge {...CONNECTION[google.state]} />
        {google.account && <span className="break-all">{google.account}</span>}
      </p>
      {google.connected_at && (
        <p>
          Connected by {google.connected_by} on {moment(google.connected_at)}.
        </p>
      )}
      {!google.set_up && (
        <Notice tone="amber">
          <p>Google isn't set up on this server. Everything else works without it.</p>
          <p>Missing, or not valid: {google.missing_settings.join(", ")}.</p>
        </Notice>
      )}
      {google.state === "needs_reconnect" && (
        <Notice tone="red">
          <p>Google no longer accepts the permission. Decisions are still saved in Mizan. Connect again.</p>
        </Notice>
      )}
      {google.state === "connected" && google.ends_soon && google.ends_at && (
        <Notice tone="amber">
          <p>
            While Mizan is in Google's Testing mode, a permission ends after 7 days: this one on{" "}
            {moment(google.ends_at)}. Connect again before then.
          </p>
        </Notice>
      )}
      {google.set_up && !isConnected && (
        <p>
          Mizan asks to see your email address, to open only the spreadsheet that you choose, and to
          send emails. It can't read your emails or your other files. Leave every box ticked.
        </p>
      )}
      {(connect.error ?? disconnect.error) && (
        <p role="alert" className="text-red-800">
          <ErrorText error={connect.error ?? disconnect.error} />
        </p>
      )}
      {disconnect.data?.withdrawn_at_google === false && (
        <Notice tone="amber">
          <p>
            Mizan has forgotten the permission, but couldn't withdraw it at Google. Remove Mizan in
            your Google account, under third-party connections.
          </p>
        </Notice>
      )}
      {isAsking ? (
        <div className="space-y-3">
          <p role="alert" className="font-medium">
            Disconnect Google? The tracker is no longer updated. Decisions still work.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              look="danger"
              disabled={isBusy}
              onClick={() => {
                setAsking(false);
                disconnect.mutate();
              }}
            >
              Yes, disconnect
            </Button>
            <Button onClick={() => setAsking(false)}>Cancel</Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          {google.set_up && (
            <Button
              look={isConnected && !mustConnect ? "plain" : "main"}
              disabled={isBusy}
              onClick={() => connect.mutate()}
            >
              {isConnected ? "Reconnect" : "Connect Google"}
            </Button>
          )}
          {isConnected && (
            <Button look="danger" disabled={isBusy} onClick={() => setAsking(true)}>
              Disconnect
            </Button>
          )}
        </div>
      )}
    </div>
  );
}
