import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { TypeQuestion } from "../components/DocumentNotices";
import { Empty, ErrorText } from "../components/states";
import { Badge, Button, Card, INPUT, LINK, Notice, Page } from "../components/ui";
import { canWork, useDocument, useUpload, type DocumentType } from "../documents";
import { A_TYPE, FAILURE, READABLE, STATUS, TYPE } from "../words";

type Uploaded = components["schemas"]["UploadOut"];
type Entry = { name: string; uploaded?: Uploaded; error?: unknown };

export function Upload({ me }: { me: Me }) {
  const upload = useUpload();
  const [type, setType] = useState<DocumentType | "">("");
  const [files, setFiles] = useState<File[]>([]);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [sending, setSending] = useState(false);
  const left = useRef(false);

  useEffect(() => {
    left.current = false;
    return () => void (left.current = true);
  }, []);

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!type) return;
    const first = entries.length;
    setEntries([...entries, ...files.map(({ name }) => ({ name }))]);
    setSending(true);
    event.currentTarget.reset(); // empties the file box; the type stays for the next ones
    setFiles([]);
    // One at a time, as the server opens them. After a logout this page is gone, and the rest
    // must not be sent as the next person.
    for (const [n, file] of files.entries()) {
      if (left.current) return;
      let answer: Partial<Entry>;
      try {
        answer = { uploaded: await upload.mutateAsync({ file, doc_type: type }) };
      } catch (error) {
        answer = { error };
      }
      setEntries((all) => all.map((entry, m) => (m === first + n ? { ...entry, ...answer } : entry)));
    }
    setSending(false);
  }

  if (!canWork(me)) return <Empty message="Your role can't upload documents." />;
  return (
    <Page title="Upload documents">
      <Notice tone="amber">Demo: use only made-up documents.</Notice>
      <Card>
        <form onSubmit={(event) => void send(event)} className="max-w-md space-y-4">
          <label className="block">
            Document type
            <select
              required
              value={type}
              onChange={(event) => setType(event.target.value as DocumentType)}
              className={INPUT}
            >
              <option value="" disabled>
                Choose…
              </option>
              {READABLE.map((type) => (
                <option key={type} value={type}>
                  {TYPE[type]}
                </option>
              ))}
            </select>
          </label>
          <div>
            <label className="block">
              Files (PDF, JPG or PNG)
              <input
                type="file"
                accept="application/pdf,image/jpeg,image/png,.pdf,.jpg,.jpeg,.png"
                multiple
                required={files.length === 0}
                aria-describedby="file-limits"
                onChange={(event) => setFiles([...(event.target.files ?? [])])}
                className={INPUT}
              />
            </label>
            <p id="file-limits" className="mt-1 text-sm text-slate-600">
              All of the same type. Up to 15 MB each. A PDF can have 20 pages. For a
              photo, lay the page flat and take it upright, one page per photo.
            </p>
          </div>
          <Button type="submit" look="main" disabled={sending}>
            {sending
              ? "Uploading…"
              : files.length
                ? `Upload ${files.length} ${files.length === 1 ? "file" : "files"}`
                : "Upload"}
          </Button>
          {sending && <p>Keep this page open until every file is uploaded.</p>}
        </form>
      </Card>
      {entries.length > 0 && (
        <Card title="Your files">
          <ul className="divide-y divide-slate-200">
            {entries.map((entry, n) => (
              <li key={n} className="space-y-2 py-3">
                <p className="font-medium break-words">{entry.name}</p>
                {entry.uploaded ? (
                  <Saved uploaded={entry.uploaded} me={me} />
                ) : entry.error !== undefined ? (
                  <p role="alert" className="text-red-800">
                    <ErrorText error={entry.error} />
                  </p>
                ) : (
                  <p className="text-slate-600">Not uploaded yet</p>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}
    </Page>
  );
}

function Saved({ uploaded, me }: { uploaded: Uploaded; me: Me }) {
  const query = useDocument(uploaded.document.id);
  const document = query.data ?? uploaded.document; // the upload's own answer comes first
  const { doc_type } = uploaded.document;
  return (
    <>
      {uploaded.already_uploaded && (
        <p>
          {uploaded.type_mismatch
            ? `Already uploaded as ${A_TYPE[doc_type]}, not as ${A_TYPE[uploaded.requested_type]}.` +
              " Nothing was changed. Open it to check which is right."
            : "Already uploaded. Nothing was changed."}
        </p>
      )}
      <p className="flex flex-wrap items-center gap-3">
        <Badge {...STATUS[document.status]} />
        <Link to={`/documents/${document.id}`} className={LINK}>
          Open
        </Link>
      </p>
      {document.failure_reason && <p>{FAILURE[document.failure_reason].words}</p>}
      {query.error && (
        <p className="text-slate-600">
          This may be out of date. <ErrorText error={query.error} />
        </p>
      )}
      {document.type_mismatch && <TypeQuestion document={document} me={me} />}
    </>
  );
}
