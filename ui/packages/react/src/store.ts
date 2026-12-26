import type { ApiMessage, HargentEvent, InboxItem, Thread, ToolCall } from "./types";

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
  });
  for (const call of m.tool_calls ?? []) {
    if (!(call.id in next.tools)) next = { ...next, tools: { ...next.tools, [call.id]: { status: "pending" } } };
  }
  return next;
}

/** Initial state from the history endpoint (checkpoints) and pending inbox items. */
export function fromHistory(thread: Thread, messages: ApiMessage[], inbox: InboxItem[]): ThreadState {
  let state: ThreadState = { ...emptyState, thread, running: thread.status === "busy" };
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
    case "run.created":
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
      const field = event.type === "message.delta" ? "text" : "reasoning";
      return upsert(s, { ...msg, [field]: msg[field] + d.delta });
    }
    case "message.completed":
      return applyApiMessage(s, d.message as ApiMessage);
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

export function pendingFor(state: ThreadState, toolCallId: string): InboxItem | undefined {
  return Object.values(state.inbox).find((i) => i.tool_call_id === toolCallId);
}
