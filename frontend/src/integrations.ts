/** Everything the Integrations page asks the API. Only an admin gets an answer. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap } from "./api/client";
import type { components } from "./api/schema";
import type { Me } from "./auth";
import { pickSpreadsheet } from "./picker";

/** What the server allows too. Here it only decides what to show. */
export const canConnect = (me: Me) => me.role === "admin";

const GOOGLE = ["integrations", "google"];

export function useGoogle() {
  return useQuery({
    queryKey: GOOGLE,
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/integrations/google", { signal })),
  });
}

/** Leaves the app for Google's page. Google sends the browser back to /integrations. */
export function useConnectGoogle() {
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/google/connect")),
    onSuccess: ({ url }) => leave.to(url),
    gcTime: 0,
  });
}

/** An object, so that a test can replace it. */
export const leave = { to: (url: string) => window.location.assign(url) };

export function useDisconnectGoogle() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: () => unwrap(api.POST("/api/v1/integrations/google/disconnect")),
    onSettled: () => client.invalidateQueries({ queryKey: ["integrations"] }),
  });
}

// ---- The tracker ----

const TRACKER = ["integrations", "tracker"];
export type Look = components["schemas"]["LookOut"];

export function useTracker() {
  return useQuery({
    queryKey: TRACKER,
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/integrations/tracker", { signal })),
  });
}

/** Opens Google's file picker. A plain call, not a query: the token must never be cached. */
export function usePickSpreadsheet() {
  return useMutation({
    mutationFn: () =>
      pickSpreadsheet(() => unwrap(api.POST("/api/v1/integrations/google/picker-token"))),
    gcTime: 0,
  });
}

export function useLook() {
  return useMutation({
    mutationFn: (body: components["schemas"]["LookIn"]) =>
      unwrap(api.POST("/api/v1/integrations/tracker/check", { body })),
  });
}

/** Everything about the tracker is asked again, also after a failure: it may be paused now. */
function useTrackerChange<Input, Output>(send: (input: Input) => Promise<Output>) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: send,
    onSettled: () => client.invalidateQueries({ queryKey: ["integrations"] }),
  });
}

export const usePrepare = () =>
  useTrackerChange((body: components["schemas"]["PrepareIn"]) =>
    unwrap(api.POST("/api/v1/integrations/tracker/prepare", { body })),
  );

export const useSendMissing = () =>
  useTrackerChange<void, components["schemas"]["SentOut"]>(() =>
    unwrap(api.POST("/api/v1/integrations/tracker/send-missing")),
  );

export const useLinkRows = () =>
  useTrackerChange<void, components["schemas"]["LinkOut"]>(() =>
    unwrap(api.POST("/api/v1/integrations/tracker/link")),
  );
