import {
  type AppendMessage,
  type ThreadMessageLike,
  useExternalStoreRuntime,
} from "@assistant-ui/react";
import { useMemo } from "react";
import type { ThreadState } from "./store.js";
import type { MessageUsage, Todo } from "./types.js";

/** The agent's todo-list tool: its calls become the turn's plan, not tool steps. */
const TODOS_TOOL = "write_todos";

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
  /** Usage of the turn's model calls, summed (absent when the server shows none). */
  usage?: TurnUsage;
  /** The plan the turn wrote (its last `write_todos` call). */
  todos?: Todo[];
};

/** Summed usage of a turn. `cost` is null when one of its models has no price. */
export type TurnUsage = {
  models: string[];
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  reasoning_tokens?: number;
  cost?: number | null;
};

const TOKEN_KEYS = ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "reasoning_tokens"] as const;

function addUsage(total: TurnUsage | undefined, usage: MessageUsage): TurnUsage {
  const next: TurnUsage = { ...(total ?? { models: [] }) };
  if (!next.models.includes(usage.model)) next.models = [...next.models, usage.model];
  for (const key of TOKEN_KEYS) {
    if (usage[key] !== undefined) next[key] = (next[key] ?? 0) + usage[key];
  }
  if ("cost" in usage) {
    const known = total === undefined || total.cost !== null;
    next.cost = known && usage.cost !== null && usage.cost !== undefined ? (total?.cost ?? 0) + usage.cost : null;
  }
  return next;
}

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
    if (m.skill) continue; // shown as a chip on the user message it came with
    if (m.role === "user") {
      close();
      out.push({
        id: m.id,
        role: "user",
        content: [{ type: "text", text: m.text }],
        ...(m.skills?.length ? { metadata: { custom: { skills: m.skills } } } : {}),
      });
      continue;
    }
    turn ??= { id: m.id, content: [], streaming: false, info: { messageId: m.id } };
    turn.info.messageId = m.id;
    if (m.reasoningMs !== undefined) turn.info.reasoningMs = (turn.info.reasoningMs ?? 0) + m.reasoningMs;
    turn.streaming ||= m.status === "streaming";
    if (m.usage) turn.info.usage = addUsage(turn.info.usage, m.usage);
    if (m.reasoning) turn.content.push({ type: "reasoning", text: m.reasoning });
    if (m.text) turn.content.push({ type: "text", text: m.text });
    for (const call of m.toolCalls) {
      if (call.name === TODOS_TOOL) {
        const todos = (call.args as { todos?: unknown }).todos;
        if (Array.isArray(todos)) turn.info.todos = todos as Todo[];
        continue;
      }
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
