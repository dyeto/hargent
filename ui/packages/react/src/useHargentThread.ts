import { useCallback, useEffect, useRef, useState } from "react";
import type { HargentClient } from "./client.js";
import { emptyState, fromHistory, reduce, type ThreadState } from "./store.js";
import { subscribeThread } from "./stream.js";
import type { Answer, Rating } from "./types.js";

/** Load a thread (history from checkpoints + pending inbox) and follow its event stream. */
export function useHargentThread(client: HargentClient, threadId: string | null) {
  const [state, setState] = useState<ThreadState>(emptyState);
  const [connection, setConnection] = useState<"open" | "reconnecting" | "idle">("idle");
  const stateRef = useRef(state);
  stateRef.current = state;

  useEffect(() => {
    if (!threadId) {
      setState(emptyState);
      return;
    }
    let closed = false;
    let unsubscribe = () => {};
    (async () => {
      const [detail, history] = await Promise.all([client.thread(threadId), client.messages(threadId)]);
      if (closed) return;
      const initial = fromHistory(detail.thread, history.messages, detail.inbox, history.feedback, history.todos);
      setState({ ...initial, running: detail.active_run !== null, activeRunId: detail.active_run?.id ?? null });
      unsubscribe = subscribeThread(
        client.streamUrl(threadId, history.last_seq),
        (event) => setState((s) => reduce(s, event)),
        setConnection,
      );
    })().catch((err) => setState((s) => ({ ...s, error: String(err?.message ?? err) })));
    return () => {
      closed = true;
      unsubscribe();
    };
  }, [client, threadId]);

  const send = useCallback(
    async (text: string, skills: string[] = []) => {
      if (!threadId) throw new Error("No thread");
      await client.send(threadId, text, skills);
    },
    [client, threadId],
  );
  const cancel = useCallback(async () => {
    const runId = stateRef.current.activeRunId;
    if (runId) await client.cancel(runId);
  }, [client]);
  const answer = useCallback(
    async (itemId: string, value: Answer) => {
      if (threadId) await client.answer(threadId, itemId, value);
    },
    [client, threadId],
  );
  const cancelInbox = useCallback(async () => {
    if (threadId) await client.cancelInbox(threadId);
  }, [client, threadId]);
  const regenerate = useCallback(async () => {
    if (threadId) await client.regenerate(threadId);
  }, [client, threadId]);
  /** Restart the conversation from an edited user message; later messages are removed. */
  const edit = useCallback(
    async (messageId: string, text: string) => {
      if (threadId) await client.editMessage(threadId, messageId, text);
    },
    [client, threadId],
  );
  const rate = useCallback(
    async (messageId: string, rating: Rating | null) => {
      if (!threadId) return;
      setState((s) => {
        const { [messageId]: _, ...rest } = s.feedback;
        return { ...s, feedback: rating ? { ...rest, [messageId]: rating } : rest };
      });
      await client.feedback(threadId, messageId, rating);
    },
    [client, threadId],
  );

  return { state, connection, send, cancel, answer, cancelInbox, regenerate, edit, rate };
}

export type HargentThread = ReturnType<typeof useHargentThread>;
