import type { ApiMessage, HargentEvent, InboxItem, MessageUsage, Rating, Thread, Todo, ToolCall } from "./types.js";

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
  /** A skill the user chose, as the message the model reads before the user's (not shown). */
  skill?: ApiMessage["skill"];
  /** On a user message: the skills chosen with it. */
  skills?: ApiMessage["skills"];
};

/** A subagent at work, keyed by the `task` tool call that runs it; `steps`: its own tool calls. */
export type SubagentRun = {
  name: string;
  description: string;
  status: "running" | "done" | "error";
  steps: ToolCall[];
};

export type ThreadState = {
  thread: Thread | null;
  order: string[];
  messages: Record<string, UiMessage>;
  tools: Record<string, ToolState>;
  inbox: Record<string, InboxItem>;
  subagents: Record<string, SubagentRun>;
  /** The agent's todo list, as it last wrote it. */
  todos: Todo[];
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
  subagents: {},
  todos: [],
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
    skill: m.skill,
    skills: m.skills,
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
  todos: Todo[] = [],
): ThreadState {
  let state: ThreadState = { ...emptyState, thread, running: thread.status === "busy", feedback, todos };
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
  if (event.ns?.length) return reduceSubagent(s, event);
  switch (event.type) {
    case "run.created": {
      const base = d.regenerate
        ? truncateAfter(s, d.regenerate.message_id)
        : d.edit
          ? truncateFrom(s, d.edit.message_id)
          : s;
      return { ...withStatus(base, "busy"), running: true, activeRunId: event.run_id, error: null };
    }
    case "run.started":
      return {
        ...withStatus(dropUnfinished(s), "busy"), running: true, activeRunId: event.run_id, error: null,
      };
    case "run.completed":
    case "run.cancelled":
      return { ...withStatus(settle(s, event.ts), "idle"), running: false, activeRunId: null };
    case "run.interrupted":
      return { ...withStatus(settle(s, event.ts), "interrupted"), running: false, activeRunId: null };
    case "run.failed":
      return {
        ...withStatus(settle(s, event.ts), "error"),
        running: false,
        activeRunId: null,
        error: String(d.error ?? "Run failed"),
      };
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
    case "state.todos":
      return { ...s, todos: (d.todos as Todo[]) ?? [] };
    case "subagent.started":
      return {
        ...s,
        subagents: {
          ...s.subagents,
          [d.tool_call_id]: { name: d.name, description: d.description ?? "", status: "running", steps: [] },
        },
      };
    case "subagent.completed":
    case "subagent.failed": {
      const run = s.subagents[d.tool_call_id];
      if (!run) return s;
      const status = event.type === "subagent.failed" ? "error" : "done";
      return { ...s, subagents: { ...s.subagents, [d.tool_call_id]: { ...run, status } } };
    }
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

/** Events from inside a subagent (`ns[0]` = its `task` tool call id): its tool calls become steps of its run. */
function reduceSubagent(s: ThreadState, event: HargentEvent): ThreadState {
  const d = event.data;
  const callId = event.ns[0]!;
  const run = s.subagents[callId];
  if (!run) return s;
  const withSteps = (calls: ToolCall[]): ThreadState => {
    const known = new Set(run.steps.map((c) => c.id));
    const added = calls.filter((c) => c.id && !known.has(c.id));
    if (!added.length) return s;
    const tools = { ...s.tools };
    for (const c of added) tools[c.id] ??= { status: "pending" };
    return { ...s, tools, subagents: { ...s.subagents, [callId]: { ...run, steps: [...run.steps, ...added] } } };
  };
  switch (event.type) {
    case "message.completed":
      return withSteps((d.message as ApiMessage).tool_calls ?? []);
    case "tool.started": {
      const next = withSteps([{ id: d.tool_call_id, name: d.name, args: d.args ?? {} }]);
      return { ...next, tools: { ...next.tools, [d.tool_call_id]: { status: "running" } } };
    }
    case "tool.completed":
    case "tool.failed":
      return applyApiMessage(s, d.message as ApiMessage);
    default:
      return s;
  }
}

function endReasoning(msg: UiMessage, ts: string): UiMessage {
  if (msg.reasoningStartedAt === undefined || msg.reasoningMs !== undefined) return msg;
  return { ...msg, reasoningMs: Math.max(0, Date.parse(ts) - msg.reasoningStartedAt) };
}

/** The run ended: a message still streaming stops there (and its reasoning timer with it). */
function settle(state: ThreadState, ts: string): ThreadState {
  const open = Object.values(state.messages).filter((m) => m.status === "streaming");
  if (!open.length) return state;
  const messages = { ...state.messages };
  for (const m of open) messages[m.id] = { ...endReasoning(m, ts), status: "complete" };
  return { ...state, messages };
}

/** Drop a user message and everything after it (an edit replaces them). */
function truncateFrom(state: ThreadState, messageId: string): ThreadState {
  const index = state.order.indexOf(messageId);
  return index > 0 ? truncateAfter(state, state.order[index - 1]) : index === 0 ? { ...state, order: [], messages: {} } : state;
}

/** A run starting again (its worker stopped) streams its answer anew: the unfinished one goes. */
function dropUnfinished(state: ThreadState): ThreadState {
  const order = state.order.filter((id) => state.messages[id]?.status !== "streaming");
  if (order.length === state.order.length) return state;
  const messages: Record<string, UiMessage> = {};
  for (const id of order) if (state.messages[id]) messages[id] = state.messages[id];
  return { ...state, order, messages };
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
