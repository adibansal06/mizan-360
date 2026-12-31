/** After a decision: the way to the next invoice of the same kind. It never opens by itself, so the
 * person sees what was saved. */
import { Link, useNavigate } from "react-router";
import type { components } from "../api/schema";
import { pageOf, useNextInvoice } from "../documents";
import { STEP } from "../words";
import { ErrorText } from "./states";
import { Button, LINK, Problem } from "./ui";

type Schemas = components["schemas"];

export function NextInvoice(props: {
  id: string;
  step: Schemas["Step"];
  result: Schemas["ResultOut"];
}) {
  const { id, step, result } = props;
  const query = useNextInvoice(id, step, result.next_step.step === step);
  const navigate = useNavigate();
  const { data } = query;

  async function open() {
    // Somebody else may have decided it since, so ask again.
    const { data: now } = await query.refetch();
    if (now?.next) void navigate(pageOf(now.next));
  }
  return (
    <div className="space-y-3 border-t border-line2 pt-4">
      <p role="status">
        {!data
          ? query.isPending && "Looking for the next invoice…"
          : data.next
            ? `${data.left} more ${data.left === 1 ? `invoice ${STEP[step].one}` : `invoices ${STEP[step].many}`}.`
            : "Nothing else is waiting."}
      </p>
      {query.error && (
        <Problem>
          <ErrorText error={query.error} />
        </Problem>
      )}
      {data && !data.next ? (
        <p>
          <Link to="/" className={LINK}>
            Home
          </Link>
        </p>
      ) : (
        <Button look="main" wide disabled={query.isFetching} onClick={() => void open()}>
          Next invoice
        </Button>
      )}
    </div>
  );
}
