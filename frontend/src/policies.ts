/** Everything the Policies pages ask the API. */
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, unwrap } from "./api/client";
import type { components } from "./api/schema";

export type Policy = components["schemas"]["PolicyOut"];
export type Found = components["schemas"]["FoundOut"];
export type Search = components["schemas"]["SearchIn"];

export function usePolicies() {
  return useQuery({
    queryKey: ["policies"],
    queryFn: ({ signal }) => unwrap(api.GET("/api/v1/policies", { signal })),
  });
}

export function usePolicy(policy_id: string) {
  return useQuery({
    queryKey: ["policies", policy_id],
    queryFn: ({ signal }) =>
      unwrap(api.GET("/api/v1/policies/{policy_id}", { params: { path: { policy_id } }, signal })),
  });
}

/** Sent once, by a click: each search may cost a call to the embedding service. */
export function useSearchPolicies() {
  return useMutation({
    mutationFn: (body: Search) => unwrap(api.POST("/api/v1/policies/search", { body })),
  });
}
