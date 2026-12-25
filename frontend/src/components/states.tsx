import { ApiError } from "../api/client";

export function Loading() {
  return (
    <p role="status" className="p-8 text-center">
      Loading…
    </p>
  );
}

export function Empty({ message }: { message: string }) {
  return <p className="p-8 text-center text-slate-600">{message}</p>;
}

/** What went wrong, in words fit for the user. */
export function ErrorText({ error }: { error?: unknown }) {
  // Any other error is a bug in the page, and its text could hold anything.
  if (!(error instanceof ApiError)) return "Something went wrong on our side";
  return (
    <>
      {error.message}
      {error.status >= 500 && error.requestId && (
        <span className="mt-1 block text-sm">Request ID: {error.requestId}</span>
      )}
    </>
  );
}

export function ErrorState({ error, onRetry }: { error?: unknown; onRetry: () => void }) {
  return (
    <div className="p-8 text-center">
      <div role="alert">
        <ErrorText error={error} />
      </div>
      <button onClick={onRetry} className="mt-4 rounded border border-slate-400 px-3 py-1">
        Try again
      </button>
    </div>
  );
}
