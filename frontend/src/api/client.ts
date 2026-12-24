import createClient from "openapi-fetch";
import type { components, paths } from "./schema";

type ErrorBody = components["schemas"]["ErrorResponse"];

/** A refusal or failure from the API. `status` is 0 when the server couldn't be reached. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export const api = createClient<paths>({
  baseUrl: window.location.origin,
  fetch: (request) => globalThis.fetch(request), // looked up on each call, so tests can replace it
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
    );
  }
  return result.data as T;
}
