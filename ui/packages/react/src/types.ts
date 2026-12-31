/** Wire types of the Hargent API. */

export type HargentEvent = {
  id: string;
  seq: number;
  sub: number;
  thread_id: string;
  run_id: string | null;
  type: string;
  ns: string[];
  data: Record<string, any>;
  ts: string;
};

export type ToolCall = { id: string; name: string; args: Record<string, unknown> };

/** One item of the agent's todo list (`write_todos`). */
export type Todo = { content: string; status: "pending" | "in_progress" | "completed" };

/** Usage of one model response, as far as the server's `chat.show_usage` allows. */
export type MessageUsage = {
  model: string;
  input_tokens?: number;
  output_tokens?: number;
  cache_read_tokens?: number;
  cache_write_tokens?: number;
  reasoning_tokens?: number;
  /** USD; null when the model has no price. */
  cost?: number | null;
};

export type ChatConfig = { show_usage: ("tokens" | "cost")[] };
export type AppConfig = { chat: ChatConfig; schedules: { enabled: boolean } };

export type ApiMessage = {
  id: string;
  role: "user" | "assistant" | "tool" | "system";
  content: string;
  tool_calls?: ToolCall[];
  tool_call_id?: string;
  name?: string;
  status?: "success" | "error";
  reasoning?: string;
  usage?: MessageUsage;
  /** A skill the user chose with `/`, as the message the model reads (not shown in the chat). */
  skill?: SkillInfo;
  /** On a user message: the skills chosen with it (shown above it). */
  skills?: SkillInfo[];
};

/** A skill users can choose with `/`. */
export type SkillInfo = { name: string; description: string };

export type Decision = "approve" | "edit" | "reject" | "respond";

export type InboxItem = {
  item_id: string;
  thread_id: string;
  run_id: string;
  interrupt_id: string;
  action_index: number;
  kind: "tool_approval" | "question" | "client_tool" | "mcp_auth" | "custom";
  message: string | null;
  tool_call_id?: string | null;
  action?: { name: string; args: Record<string, unknown> };
  allowed_decisions: Decision[];
  /** Answers to pick from (questions asked with `ask_user`). */
  options?: string[];
  value?: unknown;
  /** mcp_auth: the per-user MCP server the user is asked to connect to. */
  server?: string;
  title?: string;
  auth_type?: "oauth" | "api_key";
  help_url?: string;
  metadata: Record<string, unknown>;
};

/** A per-user MCP server, and whether the current user is connected to it. */
export type Connection = {
  server: string;
  title: string;
  description: string;
  auth_type: "oauth" | "api_key";
  help_url: string;
  connected: boolean;
  connected_at: string | null;
  last_used_at: string | null;
};

export type Thread = {
  id: string;
  agent_id: string;
  agent_version: number;
  title: string;
  status: "idle" | "busy" | "interrupted" | "error";
  /** Model the user picked for this thread; null → the agent's default model. */
  model_override: string | null;
  last_seq: number;
  archived: boolean;
  /** The schedule that started it. */
  schedule_id?: string | null;
  created_at: string;
  updated_at: string;
};

/** A task an agent runs at set times for its owner; each time starts a new chat. */
export type Schedule = {
  id: string;
  owner_id: string;
  name: string;
  agent: string;
  /** One of the agent's `allowed_models`; null: its default model. */
  model: string | null;
  task: string;
  /** 5-field cron, read in `timezone`. */
  cron: string;
  timezone: string;
  /** The cron in words ("Weekdays at 08:00"). */
  when: string;
  status: "active" | "paused";
  paused_reason: string | null;
  last_run_at: string | null;
  next_run_at: string | null;
  created_at: string;
  updated_at: string;
};

export type ScheduleInput = {
  name: string;
  agent: string;
  model: string | null;
  task: string;
  cron: string;
  timezone: string;
  active: boolean;
};

/** One time of a schedule: its chat when triggered, the reason when skipped or failed. */
export type ScheduleTime = {
  id: string;
  scheduled_for: string;
  status: "triggered" | "skipped" | "failed";
  thread_id: string | null;
  thread_title: string | null;
  error: string | null;
};

/** An event of the signed-in user's stream (`GET /api/v1/me/stream`): `ready` once subscribed (load the
 * lists then), then changes to their thread list and inbox. */
export type UserEvent =
  | { type: "ready" }
  | { type: "thread.created" | "thread.updated" | "thread.deleted"; thread: Thread }
  | { type: "inbox.created" | "inbox.resolved" | "inbox.expired"; thread: Thread; item: Record<string, unknown> };

export type Run = { id: string; thread_id: string; status: string; parent_run_id: string | null };

export type AgentInfo = {
  name: string;
  title: string;
  description: string;
  kind: string;
  version: number;
  starters: string[];
  /** Default model. */
  model: ModelChoice;
  /** Models users may pick per thread; empty → no model picker. */
  allowed_models: ModelChoice[];
  /** The agent can create schedules for the user (the `schedules` built-in tools). */
  schedules?: boolean;
};

/** A model as users see it: its reference and its title. */
export type ModelChoice = { ref: string; title: string };

/** Display info of one agent tool. */
export type ToolInfo = { name: string; title: string; source: "mcp" | "code" | "builtin"; server: string | null };

export type Rating = "up" | "down";

/** A chat shared by link: a read-only copy made when it was shared or last updated. */
export type ShareLink = {
  token: string;
  thread_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  /** Messages of the chat newer than the copy (from the chat's share link only). */
  newer?: number;
};
export type SharedChat = Omit<ShareLink, "thread_id"> & {
  agent: { name: string; title: string };
  messages: ApiMessage[];
  todos: Todo[];
  tools: ToolInfo[];
};

export type Me = {
  id: string;
  email: string;
  name: string;
  roles: string[];
  /** A local account (single sign-on accounts have none). */
  has_password: boolean;
  /** The password was set by an admin: the user chooses their own before going on. */
  must_change_password: boolean;
};

export type Answer = {
  type: Decision;
  args?: Record<string, unknown>;
  message?: string;
  value?: unknown;
  /** With approve: the tool runs without asking for the rest of the thread. */
  allow_thread?: boolean;
};
