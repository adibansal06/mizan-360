/** The invoice's lines beside the order and the receipts: big where they differ, small where they
 * agree. */
import type { ReactNode } from "react";
import { Link } from "react-router";
import type { components } from "../api/schema";
import { money, quantity } from "../format";
import { LINE_OUTCOME } from "../words";
import { earlierWords, nameOf } from "./InvoiceTop";
import { Badge, Card, LINK, NOTE, Row, Table, Td } from "./ui";

type Schemas = components["schemas"];
type Run = Schemas["RunOut"];
type Line = Schemas["LineResultOut"];

const orDash = (text: string | null, show: (text: string) => string) =>
  text === null ? "—" : show(text);

function acceptedWords({ mode, accepted, receipts }: Line) {
  if (mode === "two_way") return "Not needed for a service";
  if (accepted !== null) return quantity(accepted);
  if (mode === null) return "—";
  return receipts.length > 0 ? "Not certain" : "No receipt yet";
}

const toDocument = ({ document_id, number }: Schemas["SourceOut"], words = "") => (
  <Link key={document_id} to={`/documents/${document_id}`} className={LINK}>
    {words}
    {number ?? "without a number"}
  </Link>
);

export function Lines({ run }: { run: Run }) {
  if (run.lines.length === 0) return null;
  const isMatched = ({ outcome }: Line) =>
    outcome === "MATCHED" || outcome === "MATCHED_WITHIN_TOLERANCE";
  const differ = run.lines.filter((line) => line.outcome !== null && !isMatched(line));
  const parts = [
    differ.length > 0 && {
      title: "What doesn't agree",
      body: differ.map((line) => <Different key={line.line} run={run} line={line} />),
    },
    ...[
      { title: "What agrees", lines: run.lines.filter(isMatched) },
      { title: "Nothing to compare with", lines: run.lines.filter(({ outcome }) => outcome === null) },
    ].map(
      ({ title, lines }) =>
        lines.length > 0 && { title, body: <Small title={title} run={run} lines={lines} /> },
    ),
  ].filter((part) => part !== false);
  return (
    <Card title={parts[0]?.title} aside={run.order && <span>{toDocument(run.order, "Order ")}</span>}>
      {parts.map(({ title, body }, n) => (
        <div key={title} className={n > 0 ? "mt-6" : ""}>
          {n > 0 && <h2 className="mb-2">{title}</h2>}
          {body}
        </div>
      ))}
    </Card>
  );
}

function Box(props: { name: string; value: string; isWrong?: boolean; children?: ReactNode }) {
  const isNumber = /\d/.test(props.value);
  return (
    <div className={`min-w-0 flex-1 basis-32 rounded-box px-4 py-3 ${props.isWrong ? "bg-redbg text-redink" : "bg-bg"}`}>
      <dt className="text-note">{props.name}</dt>
      <dd className="break-words">
        <span className={`block font-bold ${isNumber ? "text-figure" : "py-2 text-heading"}`}>
          {props.value}
        </span>
        <span className="block text-note">{props.children}</span>
      </dd>
    </div>
  );
}

const receiptsOf = ({ receipts }: Line) =>
  receipts.map((receipt, n) => (
    <span key={receipt.document_id}>
      {n > 0 && ", "}
      {toDocument(receipt)}
    </span>
  ));

function Different({ run, line }: { run: Run; line: Line }) {
  const price = (text: string) => money(text, run.currency);
  const why = (wanted: (rule: string) => boolean) =>
    run.reasons.find(
      ({ rule, line: at, outcome }) =>
        at === line.line && outcome === "MISMATCH" && rule !== null && wanted(rule),
    );
  const tooMany = why((rule) => rule.startsWith("QTY_VS_"));
  const tooDear = why((rule) => rule === "PRICE_VARIANCE");
  const { order_price, invoice_price, ordered, invoiced } = line;
  const priceWords =
    order_price === invoice_price
      ? order_price && `${price(order_price)} each`
      : !tooDear && `ordered at ${orDash(order_price, price)}, billed at ${orDash(invoice_price, price)}`;
  return (
    <div className="not-first:mt-6">
      <div className="mb-3 flex flex-wrap items-start justify-between gap-x-3 gap-y-1">
        <p className="min-w-0 break-words">
          <span className="font-semibold">{nameOf(line)}</span>{" "}
          <span className={NOTE}>
            {[line.description && line.item_code, line.unit, priceWords].filter(Boolean).join(", ")}
          </span>
        </p>
        {line.outcome && <Badge {...LINE_OUTCOME[line.outcome]} />}
      </div>
      {tooDear && (
        <dl aria-label="Prices" className="mb-3 flex flex-wrap gap-3">
          <Box name="Order price" value={orDash(order_price, price)}>
            {run.order && toDocument(run.order)}
          </Box>
          <Box name="Invoice price" value={orDash(invoice_price, price)} isWrong>
            {tooDear.difference !== null && `${price(tooDear.difference)} too much, for each`}
          </Box>
        </dl>
      )}
      {(!tooDear || tooMany) && (
        <dl aria-label="Quantities" className="flex flex-wrap gap-3">
          <Box name="Ordered" value={orDash(ordered, quantity)}>
            {run.order && toDocument(run.order)}
          </Box>
          <Box name="Accepted" value={acceptedWords(line)}>
            {receiptsOf(line)}
          </Box>
          <Box name="Billed" value={orDash(invoiced, quantity)} isWrong={!!tooMany}>
            {[earlierWords(line), tooMany?.difference && `${quantity(tooMany.difference)} too many`]
              .filter(Boolean)
              .join(": ")}
          </Box>
        </dl>
      )}
      {tooDear && !tooMany && (
        <p className={NOTE}>
          {orDash(ordered, quantity)} ordered, accepted: {acceptedWords(line)},{" "}
          {orDash(invoiced, quantity)} billed {earlierWords(line)}{" "}
          {line.receipts.length > 0 && <>(receipt {receiptsOf(line)})</>}
        </p>
      )}
    </div>
  );
}

function Small({ title, run, lines }: { title: string; run: Run; lines: Line[] }) {
  const price = (text: string) => money(text, run.currency);
  const number = (label: string) => ({ label, number: true });
  const columns = [
    { label: "Item", width: "36%" },
    ...["Ordered", "Accepted", "Billed", "Price"].map(number),
  ];
  return (
    <Table label={title} columns={columns}>
      {lines.map((line) => (
        <Row key={line.line}>
          <Td>
            <p>{nameOf(line)}</p>
            <p className={NOTE}>
              {[line.description && line.item_code, line.unit].filter(Boolean).join(", ")}
            </p>
            {line.receipts.length > 0 && <p className={NOTE}>Receipt {receiptsOf(line)}</p>}
            {line.outcome === "MATCHED_WITHIN_TOLERANCE" && <Badge {...LINE_OUTCOME[line.outcome]} />}
          </Td>
          <Td>{orDash(line.ordered, quantity)}</Td>
          <Td>
            <span className="whitespace-normal">{acceptedWords(line)}</span>
          </Td>
          <Td>
            <p>{orDash(line.invoiced, quantity)}</p>
            {earlierWords(line) && (
              <p className={`whitespace-normal ${NOTE}`}>{earlierWords(line)}</p>
            )}
          </Td>
          <Td>
            <p>{orDash(line.invoice_price, price)}</p>
            {line.order_price !== line.invoice_price && (
              <p className={`whitespace-normal ${NOTE}`}>
                {line.order_price === null
                  ? "no order price"
                  : `ordered at ${price(line.order_price)}`}
              </p>
            )}
          </Td>
        </Row>
      ))}
    </Table>
  );
}
