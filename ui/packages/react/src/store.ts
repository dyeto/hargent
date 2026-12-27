import type { ApiMessage, HargentEvent, InboxItem, MessageUsage, Rating, Thread, ToolCall } from "./types";

export type ToolState = {
  status: "pending" | "running" | "done" | "error";
  result?: string;
};

export type UiMessage = {
  id: string;
  role: "user" | "assistant";
  text: string;
  reasoning: string;
  toolCalls: ToolCall[];
  status: "streaming" | "complete";
  /** Token counts and/or cost, when the server shows them. */
  usage?: MessageUsage;
  /** Reasoning duration measured while streaming (absent for history). */
  reasoningMs?: number;
  reasoningStartedAt?: number;
};

export type ThreadState = {
  thread: Thread | null;
  order: string[];
  messages: Record<string, UiMessage>;
  tools: Record<string, ToolState>;
  inbox: Record<string, InboxItem>;
  running: boolean;
  activeRunId: string | null;
  error: string | null;
  cursor: string | null;
  feedback: Record<string, Rating>;
};

export const emptyState: ThreadState = {
  thread: null,
  order: [],
  messages: {},
  tools: {},
  inbox: {},
  running: false,
  activeRunId: null,
  error: null,
  cursor: null,
  feedback: {},
};

function upsert(state: ThreadState, msg: UiMessage): ThreadState {
  const exists = msg.id in state.messages;
  return {
    ...state,
    order: exists ? state.order : [...state.order, msg.id],
    messages: { ...state.messages, [msg.id]: msg },
  };
}

function applyApiMessage(state: ThreadState, m: ApiMessage): ThreadState {
  if (m.role === "tool") {
    if (!m.tool_call_id) return state;
    const status = m.status === "error" ? "error" : "done";
    return { ...state, tools: { ...state.tools, [m.tool_call_id]: { status, result: m.content } } };
  }
  if (m.role !== "user" && m.role !== "assistant") return state;
  let next = upsert(state, {
    id: m.id,
    role: m.role,
    text: m.content,
    reasoning: m.reasoning ?? "",
    toolCalls: m.tool_calls ?? [],
    status: "complete",
    usage: m.usage,
  });
  for (const call of m.tool_calls ?? []) {
    if (!(call.id in next.tools)) next = { ...next, tools: { ...next.tools, [call.id]: { status: "pending" } } };
  }
  return next;
}

/** Initial state from the history endpoint (checkpoints) and pending inbox items. */
export function fromHistory(
  thread: Thread,
  messages: ApiMessage[],
  inbox: InboxItem[],
  feedback: Record<string, Rating> = {},
): ThreadState {
  let state: ThreadState = { ...emptyState, thread, running: thread.status === "busy", feedback };
  for (const m of messages) state = applyApiMessage(state, m);
  for (const item of inbox) state = { ...state, inbox: { ...state.inbox, [item.item_id]: item } };
  return state;
}

function withStatus(state: ThreadState, status: Thread["status"]): ThreadState {
  return state.thread ? { ...state, thread: { ...state.thread, status } } : state;
}

/** Apply one streamed event. Events already reflected in the state are harmless (upserts by id). */
export function reduce(state: ThreadState, event: HargentEvent): ThreadState {
  const d = event.data;
  const cursor = event.sub ? `${event.seq}.${event.sub}` : String(event.seq);
  const s = { ...state, cursor };
  switch (event.type) {
    case "run.created": {
      const base = d.regenerate ? truncateAfter(s, d.regenerate.message_id) : s;
      return { ...withStatus(base, "busy"), running: true, activeRunId: event.run_id, error: null };
    }
    case "run.started":
      return { ...withStatus(s, "busy"), running: true, activeRunId: event.run_id, error: null };
    case "run.completed":
    case "run.cancelled":
      return { ...withStatus(s, "idle"), running: false, activeRunId: null };
    case "run.interrupted":
      return { ...withStatus(s, "interrupted"), running: false, activeRunId: null };
    case "run.failed":
      return { ...withStatus(s, "error"), running: false, activeRunId: null, error: String(d.error ?? "Run failed") };
    case "thread.updated":
      return s.thread ? { ...s, thread: { ...s.thread, ...d } } : s;
    case "message.started": {
      if (d.message_id in s.messages) return s;
      return upsert(s, {
        id: d.message_id, role: "assistant", text: "", reasoning: "", toolCalls: [], status: "streaming",
      });
    }
    case "message.delta":
    case "reasoning.delta": {
      const msg = s.messages[d.message_id];
      if (!msg || msg.status === "complete") return s;
      if (event.type === "reasoning.delta") {
        return upsert(s, {
          ...msg,
          reasoning: msg.reasoning + d.delta,
          reasoningStartedAt: msg.reasoningStartedAt ?? Date.parse(event.ts),
        });
      }
      return upsert(s, { ...endReasoning(msg, event.ts), text: msg.text + d.delta });
    }
    case "message.completed": {
      const prev = s.messages[(d.message as ApiMessage).id];
      const next = applyApiMessage(s, d.message as ApiMessage);
      const done = next.messages[(d.message as ApiMessage).id];
      if (!prev || !done) return next;
      const timed = endReasoning(prev, event.ts);
      return upsert(next, { ...done, reasoningMs: timed.reasoningMs });
    }
    case "tool.started":
      return { ...s, tools: { ...s.tools, [d.tool_call_id]: { status: "running" } } };
    case "tool.completed":
    case "tool.failed":
      return applyApiMessage(s, d.message as ApiMessage);
    case "inbox.created":
      return { ...s, inbox: { ...s.inbox, [d.item_id]: d as InboxItem } };
    case "inbox.resolved":
    case "inbox.expired": {
      const { [d.item_id]: _, ...rest } = s.inbox;
      return { ...s, inbox: rest };
    }
    default:
      return s;
  }
}

function endReasoning(msg: UiMessage, ts: string): UiMessage {
  if (msg.reasoningStartedAt === undefined || msg.reasoningMs !== undefined) return msg;
  return { ...msg, reasoningMs: Math.max(0, Date.parse(ts) - msg.reasoningStartedAt) };
}

/** Drop everything after a user message (regenerate replaces the answer). */
function truncateAfter(state: ThreadState, messageId: string | undefined): ThreadState {
  const index = messageId ? state.order.indexOf(messageId) : -1;
  if (index < 0) return state;
  const order = state.order.slice(0, index + 1);
  const messages: Record<string, UiMessage> = {};
  for (const id of order) if (state.messages[id]) messages[id] = state.messages[id];
  return { ...state, order, messages };
}

export function pendingFor(state: ThreadState, toolCallId: string): InboxItem | undefined {
  return Object.values(state.inbox).find((i) => i.tool_call_id === toolCallId);
}
