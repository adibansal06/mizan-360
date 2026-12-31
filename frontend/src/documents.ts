/** Everything the screens ask the API about documents. */
import {
  keepPreviousData,
  useMutation,
  useQuery,
  useQueryClient,
  type QueryClient,
} from "@tanstack/react-query";
import { useRef } from "react";
import { api, ApiError, unwrap } from "./api/client";
import type { Me } from "./auth";
import type { components, paths } from "./api/schema";

type Schemas = components["schemas"];
export type Document = Schemas["DocumentDetail"];
export type Change = Required<Schemas["ChangeIn"]>;
export type DocumentType = Schemas["DocumentType"];
export type Filters = NonNullable<paths["/api/v1/documents"]["get"]["parameters"]["query"]>;

const POLL_MS = 2000;
const SYNC_POLL_MS = 5000;

/** What the server allows too. Here it only decides which buttons to show. */
export const canWork = (me: Me) => me.role !== "admin"; // upload, retry, choose the type
export const canSkipReceipt = (me: Me) => me.role === "manager"; // say that a line is a service
export const canMarkBlank = (me: Me) => me.role === "manager"; // say that nothing is on a page
export const canEditContacts = (me: Me) => me.role === "manager"; // where an email can go
export const canConfirmVendor = (me: Me) => me.role === "manager"; // or add a GSTIN to one

const isBeingRead = (document: Schemas["DocumentOut"]) =>
  document.status === "uploaded" || document.status === "processing";

/** It was read a moment ago, so its result is still coming. Later, a page stops asking for it. */
const isBeingChecked = (item: Schemas["ListedDocument"]) =>
  item.doc_type === "invoice" &&
  item.outcome === null &&
  item.status !== "failed" &&
  Date.now() - Date.parse(item.created_at) < 10 * 60_000;

/** Will it change by itself? Only then does a page keep asking. */
export const isBusy = (document: Document) =>
  isBeingRead(document) || document.check_status === "waiting";

/** An invoice opens where it is decided, once there is a result. */
export const pageOf = (item: Schemas["ListedDocument"]) =>
  `/documents/${item.id}${item.outcome ? "/result" : ""}`;

/** The address of the invoices with these filters, as the API names them. */
export function listOf(filters: Omit<Filters, "doc_type" | "cursor" | "limit">) {
  const params = new URLSearchParams({ type: "invoice" });
  for (const [name, value] of Object.entries(filters)) {
    for (const each of [value ?? []].flat()) params.append(IN_ADDRESS[name] ?? name, String(each));
  }
  return `/documents?${params}`;
}
const IN_ADDRESS: Record<string, string> = { vendor_id: "vendor", order_number: "order" };

export const one = (id: string) => ["document", id];
const explanationOf = (id: string) => [...one(id), "investigation"];
export const path = (document_id: string) => ({ params: { path: { document_id } } });

export function useDocuments(filters: Filters) {
  return useQuery({
    queryKey: ["documents", filters],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents", { params: { query: filters }, signal })),
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) =>
      state.data?.items.some((item) => isBeingRead(item) || isBeingChecked(item))
        ? POLL_MS
        : false,
  });
}

/** The numbers beside the types and the steps. */
export function useCounts(filters: Omit<Filters, "cursor" | "limit" | "sort" | "acts" | "step">) {
  return useQuery({
    queryKey: ["documents", "counts", filters],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents/counts", { params: { query: filters }, signal })),
    placeholderData: keepPreviousData,
  });
}

/** Every vendor that has documents, for the filter. */
export function useVendorOptions() {
  return useQuery({
    queryKey: ["documents", "vendors"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/documents/vendors", { signal })),
  });
}

const isReading = (home?: Schemas["HomeOut"]) =>
  !!home?.steps?.some(({ step, count }) => step === "reading" && count > 0);

export function useHome() {
  return useQuery({
    queryKey: ["documents", "home"], // so that every change to a document loads it again
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/home", { signal })),
    refetchInterval: ({ state }) => (isReading(state.data) ? 5 * POLL_MS : false),
  });
}

export function useDocument(id: string) {
  return useQuery({
    queryKey: one(id),
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents/{document_id}", { ...path(id), signal })),
    refetchInterval: ({ state }) => (state.data && isBusy(state.data) ? POLL_MS : false),
  });
}

/** Asked again when the document stops being busy, because its check may have a new result. */
export function useResult(document: Document) {
  return useQuery({
    queryKey: [...one(document.id), "result", isBusy(document)],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents/{document_id}/result", { ...path(document.id), signal })),
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) =>
      state.data?.sync?.status === "queued" ? SYNC_POLL_MS : false,
  });
}

/** Who did what, and when. */
export function useHistory(document: Document) {
  return useQuery({
    queryKey: [...one(document.id), "history", isBusy(document)],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents/{document_id}/history", { ...path(document.id), signal })),
    placeholderData: keepPreviousData,
  });
}

/** Asked each time, and never kept: the oldest other invoice with this step, and how many. */
export function useNextInvoice(id: string, step: Schemas["Step"], isStillThere: boolean) {
  const query = { doc_type: "invoice", step, sort: "oldest", limit: 2 } as const;
  return useQuery({
    queryKey: ["next-invoice", id, step],
    queryFn: async ({ signal }) => {
      const found = await unwrap(api.GET("/api/v1/documents", { params: { query }, signal }));
      const next = found.items.find((item) => item.id !== id) ?? null;
      return { next, left: next ? found.total - (isStillThere ? 1 : 0) : 0 };
    },
    gcTime: 0,
  });
}

/** Of its own, so that the page never waits for the AI. `run_id`: a new result may make it old. */
export function useInvestigation(document: Document, run_id: string) {
  return useQuery({
    queryKey: [...explanationOf(document.id), run_id],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/documents/{document_id}/investigation", { ...path(document.id), signal }),
      ),
    placeholderData: keepPreviousData,
    refetchInterval: ({ state }) =>
      state.data?.state === "waiting" && !state.data.out_of_date ? POLL_MS : false,
  });
}

/** Asked again when the document stops being busy, because its check looks for the vendor. */
export function useDocumentVendor(document: Document) {
  return useQuery({
    queryKey: [...one(document.id), "vendor", isBusy(document)],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/documents/{document_id}/vendor", { ...path(document.id), signal })),
    placeholderData: keepPreviousData,
  });
}

/** Confirmed vendors to choose from. Null: nobody has searched yet. */
export function useFindVendors(q: string | null) {
  return useQuery({
    queryKey: ["vendors", q],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/vendors", { params: { query: { q: q ?? "" } }, signal })),
    enabled: q !== null,
  });
}

/** Null: there is no picture, or not yet. */
export function usePageImage(document: Document, page_no: number) {
  return useQuery({
    queryKey: ["page-image", document.id, page_no, document.status],
    queryFn: async ({ signal }) => {
      const params = { path: { document_id: document.id, page_no } };
      try {
        return await unwrap(
          api.GET("/api/v1/documents/{document_id}/pages/{page_no}/image", {
            params,
            parseAs: "blob",
            signal,
          }),
        );
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
    staleTime: Infinity, // a page's picture never changes
  });
}

// ---- Changes. Each is sent once, by a click, and never again by itself. ----

/** The button stays off until the page shows the new state. */
export function reload(client: QueryClient, id: string) {
  void client.invalidateQueries({ queryKey: ["documents"] });
  return client.invalidateQueries({ queryKey: one(id) });
}

/** For a change to one document. A 409 means that it isn't as this page shows it, so load it. */
function useChange<Input>(id: string, send: (input: Input) => Promise<unknown>) {
  const client = useQueryClient();
  const isSending = useRef(false); // on a slow computer, clicks come before the button is off
  const { mutate, isPending, error } = useMutation({
    mutationFn: send,
    onSuccess: () => reload(client, id),
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void reload(client, id);
    },
    onSettled: () => void (isSending.current = false),
  });
  function sendOnce(input: Input, onSuccess?: () => void) {
    if (isSending.current) return;
    isSending.current = true;
    mutate(input, { onSuccess });
  }
  return { send: sendOnce, isPending, error };
}

export const useRetry = (id: string) =>
  useChange<void>(id, () => unwrap(api.POST("/api/v1/documents/{document_id}/retry", path(id))));

export const useChooseType = (id: string) =>
  useChange(id, (doc_type: DocumentType) =>
    unwrap(api.POST("/api/v1/documents/{document_id}/type", { ...path(id), body: { doc_type } })),
  );

export const useMarkBlank = ({ id, version }: Document) =>
  useChange(id, (page_no: number) =>
    unwrap(
      api.POST("/api/v1/documents/{document_id}/pages/{page_no}/blank", {
        params: { path: { document_id: id, page_no } },
        body: { version },
      }),
    ),
  );

export const useDecide = (id: string) =>
  useChange(id, (body: Schemas["DecisionIn"]) =>
    unwrap(api.POST("/api/v1/documents/{document_id}/decisions", { ...path(id), body })),
  );

export const useRetrySync = (id: string) =>
  useChange<void>(id, () =>
    unwrap(api.POST("/api/v1/documents/{document_id}/sync/retry", path(id))),
  );

export const useResolveSync = (id: string) =>
  useChange(id, (body: Schemas["ResolveIn"]) =>
    unwrap(api.POST("/api/v1/documents/{document_id}/sync/resolve", { ...path(id), body })),
  );

/** Loads only the explanation again. Everything else on the page stays as it is. */
export function useExplain(id: string) {
  const client = useQueryClient();
  const isSending = useRef(false);
  const { mutate, isPending, error } = useMutation({
    mutationFn: () =>
      unwrap(api.POST("/api/v1/documents/{document_id}/investigation", path(id))),
    onSuccess: () => client.invalidateQueries({ queryKey: explanationOf(id) }),
    onError: (error) => {
      if (error instanceof ApiError && error.status === 409) void reload(client, id);
    },
    onSettled: () => void (isSending.current = false),
  });
  function send() {
    if (isSending.current) return;
    isSending.current = true;
    mutate();
  }
  return { send, isPending, error };
}

/** After a 409 this waits for the new state, and gives its version. */
export function useCorrect(id: string) {
  const client = useQueryClient();
  const isSending = useRef(false);
  const { mutate, isPending, error } = useMutation({
    mutationFn: (body: { version: number; changes: Change[] }) =>
      unwrap(api.PATCH("/api/v1/documents/{document_id}/fields", { ...path(id), body })),
    onSuccess: () => reload(client, id),
    onError: async (error) => {
      if (error instanceof ApiError && error.status === 409) await reload(client, id);
    },
    onSettled: () => void (isSending.current = false),
  });
  function send(
    body: { version: number; changes: Change[] },
    onSaved: () => void,
    onNewer: (version: number) => void,
  ) {
    if (isSending.current) return;
    isSending.current = true;
    mutate(body, {
      onSuccess: onSaved,
      onError: () => {
        const newest = client.getQueryData<Document>(one(id));
        if (newest) onNewer(newest.version);
      },
    });
  }
  return { send, isPending, error };
}

export const useLinkVendor = (id: string) =>
  useChange(id, (body: Schemas["LinkIn"]) =>
    unwrap(api.POST("/api/v1/documents/{document_id}/vendor/link", { ...path(id), body })),
  );

export const useConfirmVendor = (id: string) =>
  useChange(id, (body: Schemas["ConfirmIn"]) =>
    unwrap(api.POST("/api/v1/documents/{document_id}/vendor/confirm", { ...path(id), body })),
  );

export function useUpload() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ file, doc_type }: { file: File; doc_type: DocumentType }) =>
      unwrap(
        api.POST("/api/v1/documents", {
          body: { file: "", doc_type }, // the generated type calls a file a string
          bodySerializer: () => {
            const form = new FormData();
            form.append("doc_type", doc_type);
            form.append("file", file);
            return form;
          },
        }),
      ),
    onSuccess: () => void client.invalidateQueries({ queryKey: ["documents"] }),
  });
}

export function useDownload(document: Document) {
  return useMutation({
    mutationFn: async () => {
      const file = await unwrap(
        api.GET("/api/v1/documents/{document_id}/file", { ...path(document.id), parseAs: "blob" }),
      );
      const link = window.document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = document.file_name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000); // after the browser has read it
    },
    gcTime: 0,
  });
}
