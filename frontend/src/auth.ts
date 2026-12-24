import { useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api, ApiError, unwrap } from "./api/client";
import type { components } from "./api/schema";

export type Me = components["schemas"]["Me"];
type Credentials = components["schemas"]["Credentials"];

const ME = ["me"];

/** The logged-in user, or null when logged out. */
export function useMe() {
  return useQuery({
    queryKey: ME,
    queryFn: async (): Promise<Me | null> => {
      try {
        return await unwrap(api.GET("/api/v1/auth/me"));
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) return null;
        throw error;
      }
    },
  });
}

export function useLogin() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (body: Credentials) => unwrap(api.POST("/api/v1/auth/login", { body })),
    onSuccess: (me) => queryClient.setQueryData(ME, me),
    gcTime: 0, // don't keep the password in memory after the login page closes
  });
}

export function useLogout() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      try {
        await unwrap(api.POST("/api/v1/auth/logout"));
      } catch (error) {
        // The session had already expired, so the user is logged out either way.
        if (!(error instanceof ApiError && error.status === 401)) throw error;
      }
    },
    onSuccess: () => forgetUser(queryClient),
  });
}

/** Drop everything the last user loaded, so the next user on this computer never sees it. */
async function forgetUser(queryClient: QueryClient) {
  await queryClient.cancelQueries(); // a late reply must not put data back
  // "me" is set to null, not removed: removing it wouldn't tell the page that the user is gone.
  queryClient.setQueryData(ME, null);
  queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== ME[0] });
  queryClient.getMutationCache().clear();
}
