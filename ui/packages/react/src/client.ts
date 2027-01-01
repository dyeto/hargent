import type {
  AgentInfo,
  Answer,
  ApiMessage,
  AppConfig,
  ChatConfig,
  Connection,
  InboxItem,
  Me,
  Rating,
  Run,
  Schedule,
  ScheduleInput,
  ScheduleTime,
  SharedChat,
  ShareLink,
  SkillInfo,
  Thread,
  Todo,
  ToolInfo,
} from "./types.js";

export class HargentApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
  }
}

/** The browser's IANA time zone, sent with each message (schedule tools use it). */
const timezone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

function readCookie(name: string): string | undefined {
  if (typeof document === "undefined") return undefined;
  const match = document.cookie.split("; ").find((c) => c.startsWith(`${name}=`));
  return match ? decodeURIComponent(match.slice(name.length + 1)) : undefined;
}

/** Hargent API client (cookie session + CSRF header, same origin by default). */
export class HargentClient {
  constructor(readonly baseUrl = "") {}

  async request<T>(method: string, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = { accept: "application/json" };
    if (body !== undefined) headers["content-type"] = "application/json";
    const csrf = readCookie("hargent_csrf");
    if (csrf && method !== "GET") headers["x-csrf-token"] = csrf;
    const res = await fetch(this.baseUrl + path, {
      method,
      headers,
      credentials: "include",
      cache: "no-store",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (res.status === 204) return undefined as T;
    const json = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = json?.error ?? {};
      throw new HargentApiError(res.status, err.code ?? "http_error", err.message ?? res.statusText, err.details);
    }
    return json as T;
  }

  // auth and setup
  authMethods = () =>
    this.request<{ setup_required: boolean; methods: { name: string; kind: "redirect" | "credentials"; title: string }[] }>(
      "GET",
      "/auth/methods",
    );
  login = (email: string, password: string) => this.request("POST", "/auth/local/login", { email, password });
  logout = () => this.request("POST", "/auth/logout");
  setup = (token: string, email: string, name: string, password: string) =>
    this.request("POST", "/setup", { token, email, name, password });
  me = () => this.request<Me>("GET", "/api/v1/me");
  changePassword = (currentPassword: string, newPassword: string) =>
    this.request("POST", "/api/v1/me/password", { current_password: currentPassword, new_password: newPassword });

  // the user's connections to per-user MCP servers
  connections = async () => (await this.request<{ connections: Connection[] }>("GET", "/api/v1/me/connections")).connections;
  /** Start an OAuth sign-in; open the URL for the user. */
  startConnect = async (server: string) =>
    (await this.request<{ authorization_url: string }>("POST", `/api/v1/me/mcp/${encodeURIComponent(server)}/connect`))
      .authorization_url;
  saveKey = (server: string, key: string) => this.request("PUT", `/api/v1/me/mcp/${encodeURIComponent(server)}/key`, { key });
  disconnect = (server: string) => this.request("DELETE", `/api/v1/me/mcp/${encodeURIComponent(server)}`);
  config = async () => (await this.request<{ chat: ChatConfig }>("GET", "/api/v1/config")).chat;
  appConfig = () => this.request<AppConfig>("GET", "/api/v1/config");

  // agents and threads
  agents = async () => (await this.request<{ agents: AgentInfo[] }>("GET", "/api/v1/agents")).agents;
  /** The agent's skills users can choose with `/`. */
  agentSkills = async (agent: string) =>
    (await this.request<{ skills: SkillInfo[] }>("GET", `/api/v1/agents/${agent}/skills`)).skills;
  agentTools = async (agent: string) =>
    (await this.request<{ tools: ToolInfo[] }>("GET", `/api/v1/agents/${agent}/tools`)).tools;
  threads = async (archived = false) =>
    (await this.request<{ threads: Thread[] }>("GET", `/api/v1/threads${archived ? "?archived=true" : ""}`)).threads;
  thread = (id: string) =>
    this.request<{ thread: Thread; inbox: InboxItem[]; active_run: Run | null; latest_agent_version: number }>(
      "GET",
      `/api/v1/threads/${id}`,
    );
  /** `skills`: chosen with `/`, added to the chat before the message. */
  createThread = (agent: string, message?: string, model?: string | null, skills: string[] = []) =>
    this.request<{ thread: Thread; run?: Run }>("POST", "/api/v1/threads", { agent, message, model, skills, timezone: timezone() });
  /** Model of the thread's next runs; null → the agent's default. */
  /** Move the thread to its agent's latest version. */
  upgradeThread = async (id: string) =>
    (await this.request<{ thread: Thread }>("POST", `/api/v1/threads/${id}/upgrade`)).thread;
  setThreadModel = (id: string, model: string | null) =>
    this.request<{ thread: Thread }>("PATCH", `/api/v1/threads/${id}`, { model });
  renameThread = (id: string, title: string) => this.request("PATCH", `/api/v1/threads/${id}`, { title });
  archiveThread = (id: string, archived: boolean) => this.request("PATCH", `/api/v1/threads/${id}`, { archived });
  deleteThread = (id: string) => this.request("DELETE", `/api/v1/threads/${id}`);
  /** The thread's share link (null: not shared) and whether links open without signing in. */
  threadShare = (id: string) =>
    this.request<{ share: ShareLink | null; public: boolean }>("GET", `/api/v1/threads/${id}/share`);
  /** Share the chat as it is now: creates its link, or updates the copy behind it. */
  share = async (id: string) => (await this.request<{ share: ShareLink }>("PUT", `/api/v1/threads/${id}/share`)).share;
  unshare = (id: string) => this.request("DELETE", `/api/v1/threads/${id}/share`);
  shares = async () => (await this.request<{ shares: ShareLink[] }>("GET", "/api/v1/shares")).shares;
  sharedChat = async (token: string) =>
    (await this.request<{ share: SharedChat }>("GET", `/api/v1/shares/${encodeURIComponent(token)}`)).share;
  messages = (id: string) =>
    this.request<{ messages: ApiMessage[]; todos?: Todo[]; feedback: Record<string, Rating>; last_seq: number }>(
      "GET",
      `/api/v1/threads/${id}/messages`,
    );
  feedback = (threadId: string, messageId: string, rating: Rating | null) =>
    this.request("POST", `/api/v1/threads/${threadId}/messages/${messageId}/feedback`, { rating });

  // runs and inbox
  send = (threadId: string, message: string, skills: string[] = []) =>
    this.request<{ run: Run }>("POST", `/api/v1/threads/${threadId}/runs`, { message, skills, timezone: timezone() });
  editMessage = (threadId: string, messageId: string, content: string) =>
    this.request<{ run: Run }>("POST", `/api/v1/threads/${threadId}/messages/${messageId}/edit`, { content });
  regenerate = (threadId: string) => this.request<{ run: Run }>("POST", `/api/v1/threads/${threadId}/regenerate`, {});
  inbox = async () => (await this.request<{ items: InboxItem[] }>("GET", "/api/v1/inbox")).items;
  cancel = (runId: string) => this.request<{ run: Run }>("POST", `/api/v1/runs/${runId}/cancel`);
  answer = (threadId: string, itemId: string, answer: Answer) =>
    this.request<{ resumed_run: Run | null }>("POST", `/api/v1/threads/${threadId}/inbox/${itemId}`, answer);
  cancelInbox = (threadId: string) => this.request("POST", `/api/v1/threads/${threadId}/inbox/cancel`);

  // schedules
  schedules = async () => (await this.request<{ schedules: Schedule[] }>("GET", "/api/v1/schedules")).schedules;
  schedule = async (id: string) => (await this.request<{ schedule: Schedule }>("GET", `/api/v1/schedules/${id}`)).schedule;
  createSchedule = async (body: ScheduleInput) =>
    (await this.request<{ schedule: Schedule }>("POST", "/api/v1/schedules", body)).schedule;
  updateSchedule = async (id: string, changes: Partial<ScheduleInput>) =>
    (await this.request<{ schedule: Schedule }>("PATCH", `/api/v1/schedules/${id}`, changes)).schedule;
  deleteSchedule = (id: string) => this.request("DELETE", `/api/v1/schedules/${id}`);
  /** Run at once, besides the planned times. */
  runSchedule = (id: string) => this.request<{ thread_id: string; run_id: string }>("POST", `/api/v1/schedules/${id}/run`);
  scheduleTimes = async (id: string) =>
    (await this.request<{ runs: ScheduleTime[] }>("GET", `/api/v1/schedules/${id}/runs`)).runs;
  /** A cron in words with its next three times; throws when it is not valid. */
  previewSchedule = (cron: string, timezone: string) =>
    this.request<{ when: string; next: string[] }>("POST", "/api/v1/schedules/preview", { cron, timezone });

  /** The signed-in user's list events (SSE, `UserEvent`). */
  userStreamUrl = () => `${this.baseUrl}/api/v1/me/stream`;
  streamUrl = (threadId: string, since: number) => `${this.baseUrl}/api/v1/threads/${threadId}/stream?since=${since}`;
}
