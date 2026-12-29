/** Everything the Integrations page asks the API. Only an admin gets an answer. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, unwrap } from "./api/client";
import type { Me } from "./auth";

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
