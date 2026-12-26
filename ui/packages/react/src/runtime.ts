import {
  type AppendMessage,
  type ThreadMessageLike,
  useExternalStoreRuntime,
} from "@assistant-ui/react";
import { useMemo } from "react";
import type { ThreadState } from "./store";

/** assistant-ui runtime over a Hargent thread state (ExternalStoreRuntime). */
export function useHargentRuntime(
  state: ThreadState,
  handlers: {
    onSend: (text: string) => Promise<void>;
    onCancel: () => Promise<void>;
    /** Replace the last answer. */
    onRegenerate?: () => Promise<void>;
  },
) {
  const messages = useMemo(() => toThreadMessages(state), [state]);
  return useExternalStoreRuntime<ThreadMessageLike>({
    messages,
    isRunning: state.running,
    convertMessage: (m) => m,
    onNew: async (message: AppendMessage) => {
      const text = message.content
        .map((p) => (p.type === "text" ? p.text : ""))
        .join("")
        .trim();
      if (text) await handlers.onSend(text);
    },
    onCancel: handlers.onCancel,
    onReload: handlers.onRegenerate ? async () => handlers.onRegenerate?.() : undefined,
  });
}

/** Data attached to each assistant turn (`message.metadata.custom`). */
export type TurnInfo = {
  /** Last model message of the turn: the one rated by feedback. */
  messageId: string;
  /** Reasoning time measured while streaming; absent for history. */
  reasoningMs?: number;
};

type Part = Exclude<ThreadMessageLike["content"], string>[number];

/**
 * One UI message per user message and per assistant turn: consecutive model messages (a model call,
 * its tool calls, the next model call, ...) are merged so a turn reads as one answer.
 */
export function toThreadMessages(state: ThreadState): ThreadMessageLike[] {
  const out: ThreadMessageLike[] = [];
  let turn: { id: string; content: Part[]; streaming: boolean; info: TurnInfo } | null = null;
  /** `active`: the run is still going, so the turn is unfinished even between its model messages. */
  const close = (active = false) => {
    if (!turn) return;
    out.push({
      id: turn.id,
      role: "assistant",
      content: turn.content,
      status: turn.streaming || active ? { type: "running" } : { type: "complete", reason: "stop" },
      metadata: { custom: turn.info },
    });
    turn = null;
  };
  for (const id of state.order) {
    const m = state.messages[id];
    if (!m) continue;
    if (m.role === "user") {
      close();
      out.push({ id: m.id, role: "user", content: [{ type: "text", text: m.text }] });
      continue;
    }
    turn ??= { id: m.id, content: [], streaming: false, info: { messageId: m.id } };
    turn.info.messageId = m.id;
    if (m.reasoningMs !== undefined) turn.info.reasoningMs = (turn.info.reasoningMs ?? 0) + m.reasoningMs;
    turn.streaming ||= m.status === "streaming";
    if (m.reasoning) turn.content.push({ type: "reasoning", text: m.reasoning });
    if (m.text) turn.content.push({ type: "text", text: m.text });
    for (const call of m.toolCalls) {
      const tool = state.tools[call.id];
      turn.content.push({
        type: "tool-call",
        toolCallId: call.id,
        toolName: call.name,
        args: call.args as Record<string, never>,
        result: tool?.result,
        isError: tool?.status === "error",
      });
    }
  }
  close(state.running);
  return out;
}
