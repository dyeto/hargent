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
  handlers: { onSend: (text: string) => Promise<void>; onCancel: () => Promise<void> },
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
  });
}

export function toThreadMessages(state: ThreadState): ThreadMessageLike[] {
  return state.order.flatMap((id): ThreadMessageLike[] => {
    const m = state.messages[id];
    if (!m) return [];
    if (m.role === "user") return [{ id: m.id, role: "user", content: [{ type: "text", text: m.text }] }];
    const content: Exclude<ThreadMessageLike["content"], string>[number][] = [];
    if (m.reasoning) content.push({ type: "reasoning", text: m.reasoning });
    if (m.text) content.push({ type: "text", text: m.text });
    for (const call of m.toolCalls) {
      const tool = state.tools[call.id];
      content.push({
        type: "tool-call",
        toolCallId: call.id,
        toolName: call.name,
        args: call.args as Record<string, never>,
        result: tool?.result,
        isError: tool?.status === "error",
      });
    }
    return [
      {
        id: m.id,
        role: "assistant",
        content,
        status: m.status === "streaming" ? { type: "running" } : { type: "complete", reason: "stop" },
      },
    ];
  });
}
