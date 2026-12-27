import { useCallback, useState } from "react";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import { DocumentNotices } from "../components/DocumentNotices";
import { VendorCard } from "../components/VendorCard";
import { Empty, ErrorText, Loaded } from "../components/states";
import { Badge, Button, ButtonLink, Card, LINK, Notice, Page, Table, Td, Th } from "../components/ui";
import { useDocument, useDownload, usePageImage, type Document } from "../documents";
import { day, money, quantity } from "../format";
import { fieldWords, inOrder, problemWords, STATUS, TYPE } from "../words";

type Schemas = components["schemas"];
type Value = Schemas["ValueOut"];
type ShowPage = (page: number) => void;

export function DocumentPage({ id, me }: { id: string; me: Me }) {
  return <Loaded query={useDocument(id)}>{(document) => <Opened document={document} me={me} />}</Loaded>;
}

function Opened({ document, me }: { document: Document; me: Me }) {
  const [page, setPage] = useState(1);
  const download = useDownload(document);
  const { fields, lines } = document;
  const wasRead = fields.length > 0;
  const currency = fields.find((field) => field.name === "currency")?.value ?? null;
  const toCheck = [...fields, ...lines.flatMap((line) => Object.values(line.cells))].some(
    (value) => value.needs_check,
  );
  const absent = fields.filter((field) => field.problem === "not_present" && !field.needs_check);
  const shown = fields.filter((field) => !absent.includes(field));
  const actions = (
    <>
      <Button disabled={download.isPending} onClick={() => download.mutate()}>
        Download the PDF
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
      {toCheck && (
        <Notice tone="amber">
          <p>
            A person must check the marked values against the page. Until then this can't count as
            matched. Values can't be corrected here yet.
          </p>
        </Notice>
      )}
      <div className="grid items-start gap-4 lg:grid-cols-2">
        <div className="min-w-0 lg:sticky lg:top-4">
          <Card title="Page">
            <PageImage document={document} page={page} onTurn={setPage} />
          </Card>
        </div>
        <Card title="What was read">
          {wasRead ? (
            <>
              <dl className="divide-y divide-slate-200">
                {shown.map((field) => (
                  <Field key={field.name} field={field} currency={currency} onPage={setPage} />
                ))}
              </dl>
              {absent.length > 0 && (
                <p className="mt-3 text-sm text-slate-600">
                  Not on the document:{" "}
                  {absent.map(({ name }) => fieldWords(name).label).join(", ")}
                </p>
              )}
            </>
          ) : (
            <Empty message="Nothing has been read from this document." />
          )}
        </Card>
      </div>
      {wasRead && (
        <>
          <VendorCard document={document} me={me} />
          <Lines title="Items" kind="line" {...{ lines, currency }} onPage={setPage} />
          <Lines title="Other charges" kind="charge" {...{ lines, currency }} onPage={setPage} />
        </>
      )}
    </Page>
  );
}

function PageImage({
  document,
  page,
  onTurn,
}: {
  document: Document;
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
            <Picture image={image} label={`Page ${page} of ${pages}`} />
          ) : (
            <Empty message="There is no picture of this page. You can download the PDF instead." />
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

/** Our reading of it, or else exactly what is printed. */
function shownAs(name: string, { value, raw_text }: Value, currency: string | null) {
  if (value === null) return raw_text ?? "—";
  switch (fieldWords(name).kind) {
    case "money":
      return money(value, currency);
    case "quantity":
      return quantity(value);
    case "rate":
      return `${value}%`;
    case "date":
      return day(value);
    case "printed":
      return raw_text ?? value;
    default:
      return value;
  }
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

const WARNING = "mt-1 rounded bg-amber-100 px-2 py-1 text-sm text-amber-950";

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
    <div data-field={field.name} className="py-2">
      <dt className="text-sm text-slate-600">{fieldWords(field.name).label}</dt>
      <dd>
        <p className="font-medium break-words">{shownAs(field.name, field, currency)}</p>
        {field.page !== null && (
          <Where page={field.page} evidence={field.evidence} onPage={onPage} />
        )}
        {field.needs_check ? (
          <p className={WARNING}>Check this: {problemWords(field.problem)}</p>
        ) : (
          field.confidence !== "verified" && (
            <p className="text-sm text-slate-600">{problemWords(field.problem)}</p>
          )
        )}
      </dd>
    </div>
  );
}

function Lines({
  title,
  kind,
  lines,
  currency,
  onPage,
}: {
  title: string;
  kind: Schemas["LineKind"];
  lines: Schemas["LineOut"][];
  currency: string | null;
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
  const matters = (cell: Value) => cell.raw_text !== null || cell.needs_check;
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
              <Where page={row.page} evidence={row.evidence} onPage={onPage} />
              {names
                .filter((name) => row.cells[name]!.needs_check)
                .map((name) => (
                  <p key={name} className={WARNING}>
                    Check {fieldWords(name).label}: {problemWords(row.cells[name]!.problem)}
                  </p>
                ))}
            </td>
          </tr>,
        ])}
      </Table>
    </Card>
  );
}
