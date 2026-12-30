/** What a person should know or do about a document, on its own page and on its result. */
import type { Me } from "../auth";
import {
  canWork,
  isBusy,
  useChooseType,
  useRetry,
  type Document,
  type DocumentType,
} from "../documents";
import type { components } from "../api/schema";
import { A_TYPE, CANT_BE_READ, FAILURE, READABLE } from "../words";
import { ErrorText } from "./states";
import { Button, Notice } from "./ui";

export function DocumentNotices({ document, me }: { document: Document; me: Me }) {
  const { status, failure_reason, check_status, unreadable_pages, scanned_pages, turned_pages } = document;
  const failure = status === "failed" && FAILURE[failure_reason ?? "internal_error"];
  const wasRead = status !== "failed" && !isBusy(document);
  const readFailedPages = unreadable_pages.length > 0 && wasRead;
  return (
    <>
      {isBusy(document) && (
        <Notice tone="blue">
          <p role="status">
            {check_status === "waiting" && "Being compared with its order and receipts. "}
            This page updates by itself.
          </p>
        </Notice>
      )}
      {failure && (
        <Notice tone="red">
          <p className="font-medium">{failure.words}</p>
          {failure.next && <p>{failure.next}</p>}
          {failure.retry && canWork(me) && <Retry id={document.id} look="main" />}
        </Notice>
      )}
      {check_status === "failed" && (
        <Notice tone="red">
          <p className="font-medium">Couldn't compare this with its order and receipts.</p>
          <p>What was read is safe, but the result may be missing or out of date.</p>
          {canWork(me) && <Retry id={document.id} words="Try again" />}
        </Notice>
      )}
      {document.type_mismatch && <TypeQuestion document={document} me={me} />}
      {scanned_pages.length > 0 && wasRead && (
        <Notice tone="blue">
          <p>
            {scanned_pages.length > 1 ? "Pages" : "Page"} {scanned_pages.join(", ")}{" "}
            {scanned_pages.length > 1 ? "are scans, so they were" : "is a scan, so it was"} read in two separate ways. Where
            the two don't agree, a person must check the value.
          </p>
          {turned_pages.map(({ page_no, degrees }) => (
            <p key={page_no}>
              Page {page_no} was scanned {degrees === 180 ? "upside down" : "sideways"}, so Mizan
              turned it.
            </p>
          ))}
        </Notice>
      )}
      {readFailedPages && (
        <Notice tone="amber">
          <p>
            {unreadable_pages.map((page) => (
              <span key={page} className="block">
                Page {page} {CANT_BE_READ}
              </span>
            ))}
          </p>
          <p>
            A row on that page could be missing, so this stays in review even when every value is
            checked. If nothing is on it, a Finance Manager can mark it as blank, under its picture.
          </p>
        </Notice>
      )}
    </>
  );
}

function Retry({ id, look, words = "Retry" }: { id: string; look?: "main"; words?: string }) {
  const retry = useRetry(id);
  return (
    <>
      <Button look={look} disabled={retry.isPending} onClick={() => retry.send()}>
        {words}
      </Button>
      <Problem error={retry.error} />
    </>
  );
}

function Problem({ error }: { error: Error | null }) {
  return (
    error && (
      <p role="alert">
        <ErrorText error={error} />
      </p>
    )
  );
}

/** Mizan never picks the type itself. Until a person does, the document isn't compared. */
export function TypeQuestion({
  document: { id, doc_type, detected_type },
  me,
}: {
  document: components["schemas"]["DocumentOut"];
  me: Me;
}) {
  const choose = useChooseType(id);
  const options: DocumentType[] = READABLE.filter((type) => type === doc_type || type === detected_type);
  const unreadable = detected_type === "credit_note" || detected_type === "other";
  return (
    <Notice tone="amber">
      <p className="font-medium">
        This was uploaded as {A_TYPE[doc_type]}, but it looks like{" "}
        {A_TYPE[detected_type ?? "other"]}. Which is it?
      </p>
      <p>
        It isn't compared with anything until someone chooses.
        {unreadable && " Mizan can read only invoices, purchase orders and goods receipts so far."}
      </p>
      {canWork(me) && (
        <div className="flex flex-wrap gap-2">
          {(unreadable ? READABLE : options).map((type) => (
            <Button key={type} disabled={choose.isPending} onClick={() => choose.send(type)}>
              It is {A_TYPE[type]}
            </Button>
          ))}
        </div>
      )}
      <Problem error={choose.error} />
    </Notice>
  );
}
