/** What the screens ask the API about questions to Ask Mizan. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef } from "react";
import { useNavigate } from "react-router";
import { api, unwrap } from "./api/client";
import type { components } from "./api/schema";

type Schemas = components["schemas"];
export type Question = Schemas["QuestionOut"];
type Conversation = Schemas["ConversationOut"];

const POLL_MS = 1000;
export const MAX_QUESTION = 500;

const keyOf = (id: string | null) => ["questions", id];

/** Null: a new one, which nothing is asked about yet. */
export function useConversation(id: string | null) {
  return useQuery({
    queryKey: keyOf(id),
    enabled: id !== null,
    queryFn: ({ signal }) =>
      unwrap(
        api.GET("/api/v1/questions/conversations/{conversation_id}", {
          params: { path: { conversation_id: id ?? "" } },
          signal,
        }),
      ),
    refetchInterval: ({ state }) =>
      state.data?.questions.some((each) => each.state === "waiting") ? POLL_MS : false,
  });
}

/** Sent once, by a click. The address then holds the conversation, so a reload finds it again. */
export function useAsk(conversation_id: string | null) {
  const client = useQueryClient();
  const navigate = useNavigate();
  const isSending = useRef(false); // on a slow computer, clicks come before the button is off
  const { mutate, isPending, error } = useMutation({
    mutationFn: (question: string) =>
      unwrap(api.POST("/api/v1/questions", { body: { question, conversation_id } })),
    onSuccess: async (asked) => {
      const id = asked.conversation_id;
      client.setQueryData<Conversation>(keyOf(id), (old) => ({
        id,
        questions: [...(old?.questions ?? []), asked],
      }));
      if (conversation_id === null) await navigate(`/ask/${id}`);
    },
    // Another tab may have asked in the meantime.
    onError: () => client.invalidateQueries({ queryKey: keyOf(conversation_id) }),
    onSettled: () => {
      isSending.current = false;
    },
  });
  function send(question: string, onSuccess?: () => void) {
    if (isSending.current) return;
    isSending.current = true;
    mutate(question, { onSuccess });
  }
  return { send, isPending, error };
}

export function useRetry(question: Question) {
  const client = useQueryClient();
  const { mutate, isPending, error } = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/questions/{question_id}/retry", {
          params: { path: { question_id: question.id } },
        }),
      ),
    onSettled: () => client.invalidateQueries({ queryKey: keyOf(question.conversation_id) }),
  });
  return { send: () => mutate(), isPending, error };
}
