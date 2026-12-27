import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

type ErrorBody = components["schemas"]["ErrorResponse"];

/** A refusal or failure from the API. `status` is 0 when the server couldn't be reached. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly code?: string,
    readonly requestId?: string,
    readonly details?: ErrorBody["error"]["details"],
  ) {
    super(message);
  }
}

/** The server says nobody is logged in. Other 401s, such as a wrong password, mean something else. */
export function isLoggedOut(error: unknown) {
  return error instanceof ApiError && error.code === "not_logged_in";
}

let abandoned = new AbortController();

/** Stop every request still running, so a late reply can't bring back the last user's data. */
export function abandonRequests() {
  abandoned.abort();
  abandoned = new AbortController();
}

export const api = createClient<paths>({
  baseUrl: window.location.origin,
  // globalThis.fetch is looked up on each call, so tests can replace it.
  fetch: (request) =>
    globalThis.fetch(request, { signal: AbortSignal.any([request.signal, abandoned.signal]) }),
});

// The server rejects a change unless this cookie's value is repeated in a header.
api.use({
  onRequest({ request }) {
    const token = /(?:^|; )mizan_csrf=([^;]*)/.exec(document.cookie)?.[1];
    if (token && request.method !== "GET") request.headers.set("X-CSRF-Token", token);
    return request;
  },
});

/** Turn an API result into its data, or throw an ApiError with a message fit for the user. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result;
  try {
    result = await call;
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again");
  }
  if (!result.response.ok) {
    // A proxy in front of the API can answer with something that isn't our error format.
    const body = result.error as Partial<ErrorBody> | undefined;
    throw new ApiError(
      result.response.status,
      body?.error?.message ?? "Something went wrong on our side",
      body?.error?.code,
      body?.error?.request_id || result.response.headers.get("X-Request-ID") || undefined,
      body?.error?.details,
    );
  }
  return result.data as T;
}
