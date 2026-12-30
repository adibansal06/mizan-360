/** What the screens ask the API about emails to a vendor, and the vendor's addresses. */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { api, unwrap } from "./api/client";
import type { components } from "./api/schema";
import { one, path, type Document } from "./documents";

type Schemas = components["schemas"];
export type Email = Schemas["EmailOut"];
export type Emails = Schemas["EmailsOut"];

const POLL_MS = 2000;
const MOVING = ["writing", "queued", "sending"];

/** Will it change by itself? */
export const isMoving = (email: Email) => MOVING.includes(email.state);

const emailsOf = (id: string) => [...one(id), "emails"];
const contactsOf = (vendor_id: string) => ["contacts", vendor_id];

export function useEmails(document: Document, run_id: string) {
  const client = useQueryClient();
  const query = useQuery({
    queryKey: [...emailsOf(document.id), run_id],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents/{document_id}/emails", { ...path(document.id), signal })),
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) => (state.data?.emails.some(isMoving) ? POLL_MS : false),
  });
  // The result says since when we wait for the supplier, so it is asked again after a new one.
  const sent = query.data?.emails.filter(({ state }) => state === "sent").length;
  const before = useRef(sent);
  useEffect(() => {
    if (before.current !== undefined && sent !== undefined && sent > before.current) {
      void client.invalidateQueries({ queryKey: [...one(document.id), "result"] });
    }
    before.current = sent;
  }, [client, document.id, sent]);
  return query;
}

/** Sent once, by a click. Whatever comes back, the page then loads how it is now: after a lost
 * answer nobody knows whether the server has done it. */
function useOnce<Input, Output>(send: (input: Input) => Promise<Output>, keys: string[][]) {
  const client = useQueryClient();
  const isSending = useRef(false); // on a slow computer, clicks come before the button is off
  const { mutate, isPending, error, reset } = useMutation({
    mutationFn: send,
    onSettled: async () => {
      await Promise.all(keys.map((queryKey) => client.invalidateQueries({ queryKey })));
      isSending.current = false;
    },
  });
  function sendOnce(input: Input, onSuccess?: () => void) {
    if (isSending.current) return;
    isSending.current = true;
    mutate(input, { onSuccess });
  }
  return { send: sendOnce, isPending, error, reset };
}

const EMAIL = "/api/v1/documents/{document_id}/emails/{email_id}";
const pathTo = (document_id: string, email_id: string) => ({
  params: { path: { document_id, email_id } },
});

export const useDraftEmail = (id: string) =>
  useOnce(
    (body: Schemas["EmailIn"]) =>
      unwrap(api.POST("/api/v1/documents/{document_id}/emails", { ...path(id), body })),
    [emailsOf(id)],
  );

export const useChangeEmail = (id: string, email_id: string) =>
  useOnce(
    (body: Schemas["EmailChange"]) => unwrap(api.PATCH(EMAIL, { ...pathTo(id, email_id), body })),
    [emailsOf(id)],
  );

/** Confirms exactly what `email` shows, if nobody has yet, and then sends that. */
export const useSendEmail = (id: string) =>
  useOnce(
    async (input: { email: Email; numbers_seen: boolean; send_another: boolean }) => {
      const { email, numbers_seen, send_another } = input;
      const sha256 = email.preview?.sha256 ?? "";
      const to = pathTo(id, email.id);
      if (email.state === "draft") {
        const body = { version: email.version, sha256, numbers_seen };
        await unwrap(api.POST(`${EMAIL}/confirm`, { ...to, body }));
      }
      return unwrap(api.POST(`${EMAIL}/send`, { ...to, body: { sha256, send_another } }));
    },
    [emailsOf(id)],
  );

export const useSettleEmail = (id: string, { id: email_id, version }: Email) =>
  useOnce(
    (was_sent: boolean) =>
      unwrap(
        api.POST(`${EMAIL}/settle`, { ...pathTo(id, email_id), body: { version, was_sent } }),
      ),
    [emailsOf(id)],
  );

// ---- The vendor's addresses ----

export function useContacts(vendor_id: string) {
  return useQuery({
    queryKey: contactsOf(vendor_id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/vendors/{vendor_id}/contacts", { params: { path: { vendor_id } }, signal }),
      ),
  });
}

export const useAddContact = (vendor_id: string, document_id: string) =>
  useOnce(
    (email: string) =>
      unwrap(
        api.POST("/api/v1/vendors/{vendor_id}/contacts", {
          params: { path: { vendor_id } },
          body: { email },
        }),
      ),
    [contactsOf(vendor_id), emailsOf(document_id)],
  );

export const useRemoveContact = (vendor_id: string, document_id: string) =>
  useOnce(
    (contact_id: string) =>
      unwrap(
        api.DELETE("/api/v1/vendors/{vendor_id}/contacts/{contact_id}", {
          params: { path: { vendor_id, contact_id } },
        }),
      ),
    [contactsOf(vendor_id), emailsOf(document_id)],
  );
