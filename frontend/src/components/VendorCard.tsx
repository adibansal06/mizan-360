/** The vendor of a document: what it is linked to and why, and a person's link or confirmation. */
import { useState, type ReactNode } from "react";
import { ApiError } from "../api/client";
import type { components } from "../api/schema";
import type { Me } from "../auth";
import {
  canConfirmVendor,
  canWork,
  useConfirmVendor,
  useDocumentVendor,
  useFindVendors,
  useLinkVendor,
  type Document,
} from "../documents";
import { moment } from "../format";
import { BECAUSE, VENDOR_STATUS } from "../words";
import { Contacts } from "./Contacts";
import { ErrorText, Loaded } from "./states";
import { Badge, Button, Card, INPUT, Notice } from "./ui";
import { CONFIRM_ID, useArrival, VENDOR_ID } from "./vendorPlaces";

type Schemas = components["schemas"];
type Link = Schemas["DocumentVendorOut"];
type Vendor = Schemas["VendorOut"];

export function VendorCard({ document, me }: { document: Document; me: Me }) {
  const query = useDocumentVendor(document);
  const card = useArrival<HTMLElement>(VENDOR_ID);
  return (
    <Card
      ref={card}
      id={VENDOR_ID}
      title="Vendor"
      aside={query.data && <Badge {...VENDOR_STATUS[query.data.status]} />}
    >
      <Loaded query={query}>
        {(link) => <Details document={document} link={link} me={me} />}
      </Loaded>
    </Card>
  );
}

function Details({ document, link, me }: { document: Document; link: Link; me: Me }) {
  const button = useArrival<HTMLButtonElement>(CONFIRM_ID);
  const confirm = useConfirmVendor(document.id);
  const choose = useLinkVendor(document.id);
  const [reason, setReason] = useState("");
  const [isChanging, setChanging] = useState(false);
  const { vendor, to_confirm, usable_gstin, gstin_to_add, look_alikes, suggestions } = link;
  const isManager = canConfirmVendor(me);
  const disabled = confirm.isPending || choose.isPending;
  const canChoose = link.can_link && canWork(me) && (gstin_to_add === null || isManager);

  function done() {
    setReason("");
    setChanging(false);
  }
  const pick = (chosen: Vendor) =>
    choose.send(
      {
        vendor_id: chosen.id,
        current_vendor_id: vendor?.id ?? null,
        add_gstin: gstin_to_add,
        reason: reason.trim() || null,
      },
      done,
    );

  const reasonInput = (
    <label className="block max-w-xl">
      Reason (optional)
      <input
        value={reason}
        onChange={(event) => setReason(event.target.value)}
        maxLength={1000}
        className={INPUT}
      />
    </label>
  );

  return (
    <div className="space-y-3">
      <p className="font-medium break-words">
        {vendor ? (vendor.name ?? "Name not readable") : "Not linked to a vendor"}
      </p>
      {vendor && <Origin link={link} />}
      {vendor?.status === "confirmed" && (
        <Contacts vendor_id={vendor.id} document_id={document.id} me={me} />
      )}

      {suggestions.map(({ vendor: suggested, because }, n) => (
        <div key={suggested.id} className="space-y-3">
          <p>{BECAUSE[because]}</p>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(14rem,1fr))] gap-3">
            <Facts title="Printed on this document" names={link.printed_name} gstins={link.printed_gstin} />
            <Facts title="Suggested vendor" names={suggested.name} gstins={suggested.gstins.join(", ")} />
          </div>
          {link.can_link && gstin_to_add && !isManager && (
            <p>A Finance Manager must add this GSTIN to the vendor.</p>
          )}
          {canChoose && gstin_to_add && (
            <p>
              Linking adds the GSTIN {gstin_to_add} to this vendor, so its next invoice links by
              itself.
            </p>
          )}
          {link.can_link && usable_gstin && !gstin_to_add && (
            <p>
              The GSTIN {usable_gstin} wasn't found on the page, so it isn't added to the vendor.
            </p>
          )}
          {canChoose && n === 0 && reasonInput}
          {canChoose && (
            <Button disabled={disabled} onClick={() => pick(suggested)}>
              Link to this vendor
            </Button>
          )}
        </div>
      ))}
      {link.status === "none" && usable_gstin === null && (
        <p>
          No vendor was found. This document has no GSTIN that Mizan can rely on, so it can't be
          linked by itself.
        </p>
      )}

      {to_confirm &&
        (isManager ? (
          <>
            <Facts
              title="You accept exactly this"
              names={to_confirm.name}
              gstins={to_confirm.gstins.join(", ")}
              pan={to_confirm.pan}
            />
            {to_confirm.gstins_on_no_document.length > 0 && (
              <Notice tone="amber">
                <p>
                  No document shows {to_confirm.gstins_on_no_document.join(", ")} now. It may be left
                  over from a misread value. If you confirm, it is accepted too.
                </p>
              </Notice>
            )}
            {look_alikes.length > 0 && (
              <Notice tone="amber">
                <p>
                  You already know a different company with a similar name. A fake vendor often looks
                  like a real one, so compare them first.
                </p>
                <ul className="mt-2 list-disc pl-5">
                  <li>
                    New: {to_confirm.name}, GSTIN {to_confirm.gstins.join(", ")}
                  </li>
                  {look_alikes.map((known) => (
                    <li key={known.id}>
                      Known: {known.name ?? "Name not readable"}, GSTIN {known.gstins.join(", ")}
                    </li>
                  ))}
                </ul>
              </Notice>
            )}
            {reasonInput}
            <Button
              ref={button}
              id={CONFIRM_ID}
              disabled={disabled}
              onClick={() =>
                confirm.send({ accepted: to_confirm, reason: reason.trim() || null }, done)
              }
            >
              Confirm this vendor
            </Button>
          </>
        ) : (
          <p>A Finance Manager must confirm this new vendor.</p>
        ))}

      {canChoose &&
        usable_gstin === null &&
        (vendor === null || isChanging ? (
          <>
            {suggestions.length === 0 && reasonInput}
            <Finder current={vendor?.id} disabled={disabled} onPick={pick} />
          </>
        ) : (
          <Button onClick={() => setChanging(true)}>Change the vendor</Button>
        ))}
      <Problem error={confirm.error ?? choose.error} />
    </div>
  );
}

function Origin({ link }: { link: Link }) {
  const { vendor } = link;
  return (
    <div className="text-note text-mut">
      <p className="break-words">GSTIN {vendor?.gstins.join(", ")}</p>
      <p>
        {link.linked_via === "gstin" ? "Linked by its GSTIN" : `Linked by ${link.linked_by}`}
        {link.linked_at && `, ${moment(link.linked_at)}`}
      </p>
      {vendor?.confirmed_by && vendor.confirmed_at && (
        <p>
          Vendor confirmed by {vendor.confirmed_by}, {moment(vendor.confirmed_at)}
        </p>
      )}
    </div>
  );
}

function Facts(props: {
  title: string;
  names: string | null;
  gstins: string | null;
  pan?: string;
}) {
  const row = (label: string, value: ReactNode) => (
    <div>
      <dt className="text-note text-mut">{label}</dt>
      <dd className="break-words">{value}</dd>
    </div>
  );
  return (
    <div role="group" aria-label={props.title} className="rounded-control border border-line p-3">
      <p className="mb-2 font-medium">{props.title}</p>
      <dl className="space-y-2">
        {row("Name", props.names ?? "Not readable")}
        {row("GSTIN", props.gstins || "None")}
        {props.pan && row("PAN", props.pan)}
      </dl>
    </div>
  );
}

function Finder(props: { current?: string; disabled: boolean; onPick: (vendor: Vendor) => void }) {
  const [text, setText] = useState("");
  const [q, setQ] = useState<string | null>(null);
  const found = useFindVendors(q);
  const others = found.data?.items.filter((vendor) => vendor.id !== props.current);
  return (
    <div className="max-w-xl space-y-3">
      <form
        className="flex items-end gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          setQ(text.trim());
        }}
      >
        <label className="block grow">
          Find another vendor
          <input
            value={text}
            onChange={(event) => setText(event.target.value)}
            maxLength={100}
            className={INPUT}
          />
        </label>
        <Button type="submit">Find</Button>
      </form>
      {q !== null && (
        <Loaded query={found}>
          {() =>
            others?.length ? (
              <ul className="divide-y divide-line2">
                {others.map((vendor) => (
                  <li key={vendor.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                    <span className="min-w-0 break-words">
                      <span className="block">{vendor.name ?? "Name not readable"}</span>
                      <span className="text-note text-mut">GSTIN {vendor.gstins.join(", ")}</span>
                    </span>
                    <Button disabled={props.disabled} onClick={() => props.onPick(vendor)}>
                      Link to this vendor
                    </Button>
                  </li>
                ))}
              </ul>
            ) : (
              <p>No confirmed vendor was found.</p>
            )
          }
        </Loaded>
      )}
    </div>
  );
}

function Problem({ error }: { error: Error | null }) {
  if (!error) return null;
  const isNewer = error instanceof ApiError && error.code === "vendor_changed";
  return (
    <Notice tone={isNewer ? "amber" : "red"}>
      <p role="alert">
        {isNewer ? (
          "The vendor changed while you were looking at it. Nothing was saved. This is how it is now."
        ) : (
          <ErrorText error={error} />
        )}
      </p>
    </Notice>
  );
}
