import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError, isLoggedOut } from "./api/client";
import { ME } from "./auth";

/** The rules every request follows. The app and the tests both use this. */
export function makeQueryClient() {
  // The session may have ended. /auth/me decides, and the app follows its answer.
  function onError(error: Error) {
    if (isLoggedOut(error)) void queryClient.invalidateQueries({ queryKey: ME });
  }
  const queryClient: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      // "always": when offline, fail at once and say so. The default would wait silently, and
      // send a waiting change by itself later.
      queries: {
        networkMode: "always",
        refetchOnReconnect: true,
        retry: (failures, error) => failures < 1 && mayPassOnItsOwn(error),
      },
      mutations: { networkMode: "always", retry: false },
    },
  });
  return queryClient;
}

/** A network error or a failure on the server's side, never a refusal (4xx). */
function mayPassOnItsOwn(error: Error) {
  return error instanceof ApiError && (error.status === 0 || error.status >= 500);
}
