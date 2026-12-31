/** The email addresses of a vendor. An email can go to no other. */
import { useState } from "react";
import type { Me } from "../auth";
import { canEditContacts } from "../documents";
import { useAddContact, useContacts, useRemoveContact } from "../emails";
import { moment } from "../format";
import { ErrorText, Loaded } from "./states";
import { Button, INPUT } from "./ui";
import { ADDRESS_ID, useArrival } from "./vendorPlaces";

export function Contacts(props: { vendor_id: string; document_id: string; me: Me }) {
  const { vendor_id, document_id, me } = props;
  const query = useContacts(vendor_id);
  const add = useAddContact(vendor_id, document_id);
  const remove = useRemoveContact(vendor_id, document_id);
  const input = useArrival<HTMLInputElement>(ADDRESS_ID);
  const [address, setAddress] = useState("");
  const isManager = canEditContacts(me);
  const isBusy = add.isPending || remove.isPending;
  const error = add.error ?? remove.error;
  return (
    <section className="space-y-2">
      <h3 className="font-semibold">Email addresses</h3>
      <Loaded query={query}>
        {({ items }) =>
          items.length === 0 ? (
            <p>
              No address yet, so no email can be sent.
              {!isManager && " A Finance Manager can add one."}
            </p>
          ) : (
            <ul className="divide-y divide-line2">
              {items.map(({ id, email, added_by, added_at }) => (
                <li key={id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                  <span className="min-w-0 break-words">
                    <span className="block break-all">{email}</span>
                    <span className="text-note text-mut">
                      Added by {added_by}, {moment(added_at)}
                    </span>
                  </span>
                  {isManager && (
                    <Button
                      look="small"
                      aria-label={`Remove ${email}`}
                      disabled={isBusy}
                      onClick={() => {
                        add.reset();
                        remove.send(id);
                      }}
                    >
                      Remove
                    </Button>
                  )}
                </li>
              ))}
            </ul>
          )
        }
      </Loaded>
      {isManager && (
        <form
          className="max-w-xl space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            remove.reset();
            add.send(address.trim(), () => setAddress(""));
          }}
        >
          <p className="text-note text-mut">
            Take it from a source you already trust, never from this invoice: whoever forges an
            invoice prints their own address.
          </p>
          <div className="flex flex-wrap items-end gap-2">
            <label className="block min-w-0 grow">
              Add an address
              <input
                ref={input}
                id={ADDRESS_ID}
                type="email"
                required
                autoComplete="off"
                maxLength={254}
                value={address}
                onChange={(event) => setAddress(event.target.value)}
                className={INPUT}
              />
            </label>
            <Button type="submit" disabled={isBusy}>
              Add
            </Button>
          </div>
        </form>
      )}
      {error && (
        <p role="alert" className="text-redink">
          <ErrorText error={error} />
        </p>
      )}
    </section>
  );
}
