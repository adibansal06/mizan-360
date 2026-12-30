import { useCallback, useState } from "react";
import { useSearchParams } from "react-router";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { Checked, Corrections, ToCheck, useIsEditing } from "../components/Correct";
import { DocumentNotices } from "../components/DocumentNotices";
import { VendorCard } from "../components/VendorCard";
import { Empty, ErrorText, Loaded } from "../components/states";
import { Badge, Button, ButtonLink, Card, LINK, Notice, Page, Table, Td, Th } from "../components/ui";
import {
  canMarkBlank,
  canWork,
  useDocument,
  useDownload,
  useMarkBlank,
  usePageImage,
  type Document,
} from "../documents";
import { moment, shownAs } from "../format";
import { fieldWords, inOrder, STATUS, TYPE } from "../words";

type Schemas = components["schemas"];
type Value = Schemas["ValueOut"];
type ShowPage = (page: number) => void;

export function DocumentPage({ id, me }: { id: string; me: Me }) {
  return (
    <Loaded query={useDocument(id)}>
      {(document) => (
        <Corrections document={document} me={me}>
          <Opened document={document} me={me} />
        </Corrections>
      )}
    </Loaded>
  );
}

function Opened({ document, me }: { document: Document; me: Me }) {
  // A link from an explanation opens the page that holds the value.
  const asked = useSearchParams()[0].get("page");
  const [page, setPage] = useState(
    () => Array.from({ length: document.page_count }, (_, n) => n + 1).find((n) => `${n}` === asked) ?? 1,
  );
  const download = useDownload(document);
  const { fields, lines } = document;
  const wasRead = fields.length > 0;
  const currency = fields.find((field) => field.name === "currency")?.value ?? null;
  const isAbsent = (field: Schemas["FieldOut"]) =>
    field.problem === "not_present" && !field.needs_check;
  const canCorrect = canWork(me) && !document.type_mismatch;
  const actions = (
    <>
      <Button disabled={download.isPending} onClick={() => download.mutate()}>
        Download the file
      </Button>
      {document.doc_type === "invoice" && wasRead && (
        <ButtonLink look="main" to={`/documents/${document.id}/result`}>
          See the result
        </ButtonLink>
      )}
    </>
  );
  return (
    <Page title={document.document_number ?? document.file_name} actions={actions}>
      <p className="flex flex-wrap items-center gap-3">
        {TYPE[document.doc_type]} <Badge {...STATUS[document.status]} />
        <span className="text-sm break-words text-slate-600">File: {document.file_name}</span>
      </p>
      {download.error && (
        <Notice tone="red">
          <p role="alert">
            <ErrorText error={download.error} />
          </p>
        </Notice>
      )}
      <DocumentNotices document={document} me={me} />
      <ToCheck />
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="min-w-0 lg:sticky lg:top-4">
          <Card title="Page">
            <PageImage document={document} me={me} page={page} onTurn={setPage} />
          </Card>
        </div>
        <Card title="What was read">
          {wasRead ? (
            <Fields {...{ fields, currency, isAbsent, canCorrect }} onPage={setPage} />
          ) : (
            <Empty message="Nothing has been read from this document." />
          )}
        </Card>
      </div>
      {wasRead && (
        <>
          <VendorCard document={document} me={me} />
          <Lines title="Items" kind="line" {...{ lines, currency, canCorrect }} onPage={setPage} />
          <Lines title="Other charges" kind="charge" {...{ lines, currency, canCorrect }} onPage={setPage} />
        </>
      )}
    </Page>
  );
}

function Fields({
  fields,
  currency,
  isAbsent,
  canCorrect,
  onPage,
}: {
  fields: Schemas["FieldOut"][];
  currency: string | null;
  isAbsent: (field: Schemas["FieldOut"]) => boolean;
  canCorrect: boolean;
  onPage: ShowPage;
}) {
  const [isAdding, setAdding] = useState(false);
  const absent = fields.filter(isAbsent);
  // A reload can move a field here while someone is typing in it.
  const showsAll = useIsEditing(absent.map(({ name }) => name)) || isAdding;
  const shown = showsAll ? fields : fields.filter((field) => !isAbsent(field));
  return (
    <>
      <dl className="divide-y divide-slate-200">
        {shown.map((field) => (
          <Field key={field.name} field={field} currency={currency} onPage={onPage} />
        ))}
      </dl>
      {absent.length > 0 && !showsAll && (
        <div className="mt-3 space-y-2 text-sm text-slate-600">
          <p>Not on the document: {absent.map(({ name }) => fieldWords(name).label).join(", ")}</p>
          {canCorrect && (
            <Button look="small" onClick={() => setAdding(true)}>
              Add a value that was missed
            </Button>
          )}
        </div>
      )}
    </>
  );
}

function PageImage({
  document,
  me,
  page,
  onTurn,
}: {
  document: Document;
  me: Me;
  page: number;
  onTurn: ShowPage;
}) {
  const query = usePageImage(document, page);
  const pages = document.page_count;
  return (
    <>
      <Loaded query={query}>
        {(image) =>
          image ? (
            <>
              <Picture image={image} label={`Page ${page} of ${pages}`} />
              <BlankPage key={page} document={document} me={me} page={page} />
            </>
          ) : (
            <Empty message="There is no picture of this page. You can download the file instead." />
          )
        }
      </Loaded>
      {pages > 1 && (
        <div className="mt-3 flex items-center justify-between gap-2">
          <Button disabled={page <= 1} onClick={() => onTurn(page - 1)}>
            Previous page
          </Button>
          <span>
            {page} / {pages}
          </span>
          <Button disabled={page >= pages} onClick={() => onTurn(page + 1)}>
            Next page
          </Button>
        </div>
      )}
    </>
  );
}

/** Under the picture, so nobody can say that a page is blank without seeing it. */
function BlankPage({ document, me, page }: { document: Document; me: Me; page: number }) {
  const [isSure, setSure] = useState(false);
  const mark = useMarkBlank(document);
  const marked = document.blank_pages.find(({ page_no }) => page_no === page);
  if (marked) {
    return (
      <p className="mt-2 text-sm text-slate-600">
        Marked as blank by {marked.by} · {moment(marked.at)}
      </p>
    );
  }
  if (!document.unreadable_pages.includes(page)) return null;
  if (!canMarkBlank(me)) {
    return <p className="mt-2 text-sm">Nothing on it? A Finance Manager can mark this page as blank.</p>;
  }
  return (
    <div className="mt-3 space-y-2">
      <label className="flex items-start gap-2">
        <input
          type="checkbox"
          checked={isSure}
          onChange={(event) => setSure(event.target.checked)}
          className="mt-1"
        />
        I have looked at page {page}, and nothing is on it. This can't be undone.
      </label>
      <Button disabled={!isSure || mark.isPending} onClick={() => mark.send(page)}>
        Mark page {page} as blank
      </Button>
      {mark.error && (
        <p role="alert">
          <ErrorText error={mark.error} />
        </p>
      )}
    </div>
  );
}

function Picture({ image, label }: { image: Blob; label: string }) {
  const show = useCallback(
    (element: HTMLImageElement) => {
      const url = URL.createObjectURL(image);
      element.src = url;
      return () => URL.revokeObjectURL(url);
    },
    [image],
  );
  return <img ref={show} alt={label} className="w-full border border-slate-200" />;
}

function Where({ page, evidence, onPage }: { page: number; evidence: string | null; onPage: ShowPage }) {
  return (
    <p className="text-sm break-words text-slate-600">
      <button type="button" onClick={() => onPage(page)} className={LINK}>
        Page {page}
      </button>
      {evidence && <> “{evidence}”</>}
    </p>
  );
}

function Field({
  field,
  currency,
  onPage,
}: {
  field: Schemas["FieldOut"];
  currency: string | null;
  onPage: ShowPage;
}) {
  return (
    <div className="py-2">
      <Checked place={{ name: field.name }} value={field} currency={currency}>
        <dt className="text-sm text-slate-600">{fieldWords(field.name).label}</dt>
        <dd>
          <p className="font-medium break-words">{shownAs(field.name, field, currency)}</p>
          {field.page !== null && (
            <Where page={field.page} evidence={field.evidence} onPage={onPage} />
          )}
        </dd>
      </Checked>
    </div>
  );
}

function Lines({
  title,
  kind,
  lines,
  currency,
  canCorrect,
  onPage,
}: {
  title: string;
  kind: Schemas["LineKind"];
  lines: Schemas["LineOut"][];
  currency: string | null;
  canCorrect: boolean;
  onPage: ShowPage;
}) {
  const rows = lines.filter((line) => line.kind === kind);
  if (rows.length === 0) {
    return kind === "line" ? (
      <Card title={title}>
        <Empty message="No line was read from this document." />
      </Card>
    ) : null;
  }
  // A column that is empty in every row isn't printed on this document.
  const matters = (cell: Value) =>
    cell.raw_text !== null || cell.needs_check || cell.correction !== null;
  const names = inOrder(
    Object.keys(rows[0]!.cells).filter((name) => rows.some((row) => matters(row.cells[name]!))),
  );
  const isNumber = (name: string) => ["money", "quantity", "rate"].includes(fieldWords(name).kind);
  const head = names.map((name) => (
    <Th key={name} number={isNumber(name)}>
      {fieldWords(name).label}
    </Th>
  ));
  return (
    <Card title={title}>
      <Table label={title} head={head}>
        {rows.flatMap((row) => [
          <tr key={row.position} className="border-b-0!">
            {names.map((name) => (
              <Td key={name} number={isNumber(name)}>
                {shownAs(name, row.cells[name]!, currency)}
              </Td>
            ))}
          </tr>,
          <tr key={`${row.position}-evidence`}>
            <td colSpan={names.length} className="px-4 pb-3">
              <RowDetails {...{ row, currency, canCorrect, onPage }} />
            </td>
          </tr>,
        ])}
      </Table>
    </Card>
  );
}

/** Under the row's figures. On a phone it stays in view while the table scrolls sideways. */
function RowDetails({
  row,
  currency,
  canCorrect,
  onPage,
}: {
  row: Schemas["LineOut"];
  currency: string | null;
  canCorrect: boolean;
  onPage: ShowPage;
}) {
  const [showsAll, setShowsAll] = useState(false);
  const names = inOrder(Object.keys(row.cells));
  const matters = ({ needs_check, correction }: Value) => needs_check || correction !== null;
  const quiet = names.filter((name) => !matters(row.cells[name]!));
  const isOpen = useIsEditing(quiet.map((name) => `${row.kind}.${row.position}.${name}`)) || showsAll;
  const shown = isOpen ? names : names.filter((name) => !quiet.includes(name));
  return (
    <div className="sticky left-4 w-[min(36rem,calc(100vw-5rem))] space-y-3">
      <Where page={row.page} evidence={row.evidence} onPage={onPage} />
      {shown.map((name) => (
        <Checked key={name} place={{ name, row }} value={row.cells[name]!} currency={currency}>
          <p className="text-sm">
            <span className="text-slate-600">{fieldWords(name).label}</span>{" "}
            <span className="font-medium break-words">
              {shownAs(name, row.cells[name]!, currency)}
            </span>
          </p>
        </Checked>
      ))}
      {canCorrect && !isOpen && (
        <Button look="small" onClick={() => setShowsAll(true)}>
          Correct a value in {row.kind === "charge" ? "charge" : "row"} {row.position}
        </Button>
      )}
    </div>
  );
}
