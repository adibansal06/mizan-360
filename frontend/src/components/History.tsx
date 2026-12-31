/** Who did what with this invoice, and when. */
import { useHistory, type Document } from "../documents";
import { moment } from "../format";
import { HISTORY } from "../words";
import { Loaded } from "./states";
import { Card, NOTE, ROWS } from "./ui";

const WHO = { mizan: "Mizan", program: "Another program" };

export function History({ document }: { document: Document }) {
  return (
    <Card title="History">
      <Loaded query={useHistory(document)}>
        {({ items }) =>
          items.length === 0 ? (
            <p>Nothing has happened yet.</p>
          ) : (
            <ol className={ROWS}>
              {items.map(({ action, who, name, at }, n) => (
                <li key={n} className="flex flex-wrap justify-between gap-x-4 py-2.5">
                  <span className="min-w-0 break-words">
                    {who === "person" ? name : WHO[who]} {HISTORY[action]}.
                  </span>
                  <time dateTime={at} className={NOTE}>
                    {moment(at)}
                  </time>
                </li>
              ))}
            </ol>
          )
        }
      </Loaded>
    </Card>
  );
}
