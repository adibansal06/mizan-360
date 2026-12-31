import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router";
import { abandonRequests, api, isLoggedOut, unwrap } from "./api/client";
import type { components } from "./api/schema";

export type Me = components["schemas"]["Me"];
type Credentials = components["schemas"]["Credentials"];
/** The logged-in user; null when nobody is; "expired" when somebody was, until the session ended. */
type Session = Me | null | "expired";

export const ME = ["me"];

export function useSession() {
  return useQuery({
    queryKey: ME,
    queryFn: async ({ client, signal }): Promise<Session> => {
      let me: Me | null = null;
      try {
        me = await unwrap(api.GET("/api/v1/auth/me", { signal }));
      } catch (error) {
        if (!isLoggedOut(error)) throw error;
      }
      signal.throwIfAborted(); // someone logged in or out meanwhile, so this answer is old
      const before = client.getQueryData<Session>(ME) ?? null;
      const idBefore = before === "expired" ? undefined : before?.id;
      // The session ended, or someone else logged in from another tab.
      if (me?.id !== idBefore) forgetData(client);
      return me ?? (before && "expired");
    },
  });
}

export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Credentials) => unwrap(api.POST("/api/v1/auth/login", { body })),
    onSuccess: (me) => changeUser(queryClient, me),
    gcTime: 0, // don't keep the password in memory after the login page closes
  });
}

/** What the server allows too. Here it only decides what to show. */
export const canSeeHealth = (me: Me) => me.role === "admin";

export function useChangePassword() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: components["schemas"]["PasswordIn"]) =>
      unwrap(api.POST("/api/v1/auth/password", { body })),
    onSuccess: (me) => queryClient.setQueryData<Session>(ME, me), // the same person goes on
    gcTime: 0,
  });
}

export function useLogout() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  return useMutation({
    mutationFn: async () => {
      try {
        await unwrap(api.POST("/api/v1/auth/logout"));
      } catch (error) {
        // The session had already expired, so the user is logged out either way.
        if (!isLoggedOut(error)) throw error;
      }
    },
    onSuccess: () => {
      // Leave the page first, or the next person to log in would be sent back to it.
      void navigate("/", { replace: true });
      changeUser(queryClient, null);
    },
  });
}

function changeUser(queryClient: QueryClient, me: Me | null) {
  void queryClient.cancelQueries({ queryKey: ME }); // its answer would be about the last user
  // "me" is replaced, not removed: removing it wouldn't tell the page that the user changed.
  queryClient.setQueryData<Session>(ME, me);
  forgetData(queryClient);
}

/** Drop everything the last user loaded, so the next user on this computer never sees it. */
function forgetData(queryClient: QueryClient) {
  abandonRequests();
  queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== ME[0] });
  queryClient.getMutationCache().clear();
}
