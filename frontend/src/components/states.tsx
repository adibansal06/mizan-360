import type { UseQueryResult } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { ApiError } from "../api/client";
import { Button, Notice } from "./ui";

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

/** Loading, then the error or the data. If only an update fails, the older data stays. */
export function Loaded<T>({
  query,
  children,
}: {
  query: UseQueryResult<T>;
  children: (data: T) => ReactNode;
}) {
  if (query.data === undefined) {
    if (query.error === null) return <Loading />;
    return <ErrorState error={query.error} onRetry={() => void query.refetch()} />;
  }
  return (
    <>
      {query.error && (
        <Notice tone="amber">
          <p role="alert">
            This may be out of date. <ErrorText error={query.error} />
          </p>
        </Notice>
      )}
      {children(query.data)}
    </>
  );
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
      <div className="mt-4">
        <Button onClick={onRetry}>Try again</Button>
      </div>
    </div>
  );
}
