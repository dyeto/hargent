import { HargentApiError, type Schedule } from "@hargent/react";
import { client } from "../client";

export type Source = "code" | "file" | "admin" | "plugin";
export type ModelPrice = { input: number; output: number; cache_read: number | null; cache_write: number | null };
export type ModelEntry = { key: string; title: string; price?: ModelPrice | null };

export type Provider = {
  name: string;
  type: "openai_compatible" | "anthropic" | "google";
  base_url: string | null;
  api_key: string | null;
  headers: Record<string, string>;
  models: ModelEntry[];
  source: Source;
  editable: boolean;
  version: number;
};

export type McpServer = {
  name: string;
  title: string;
  description: string;
  transport: "http" | "sse" | "stdio";
  url: string | null;
  command: string | null;
  headers: Record<string, string>;
  /** none: one connection shared by everyone; oauth or api_key: each user connects with their own account;
   * obo: each user's calls use the account they signed in to Hargent with (single sign-on). */
  auth_type: "none" | "oauth" | "api_key" | "obo";
  oauth: { client_id: string; client_secret: string; scopes: string[] } | null;
  api_key: { header: string; scheme: string; help_url: string } | null;
  obo: { audience: string; scopes: string[] } | null;
  approval: string[] | null;
  timeout_s: number;
  source: Source;
  editable: boolean;
  /** False: agents get no tools from it (a plugin's server that is disabled or needs a value). */
  enabled: boolean;
  version: number;
};

export type McpToolInfo = { name: string; title: string; description: string; tags: string[] };

export type McpRef = { server: string; include: string[]; exclude: string[]; approval: string[] | null; always_load?: string[] };
/** MCP tools loaded when needed: `auto` once they are many, `on` always, `off` never. */
export type Toolsets = "auto" | "on" | "off";
export type BuiltinTools = { todos: boolean | string[]; files: boolean | string[]; schedules?: boolean | string[] };
export type ContextSpec = { large_result_tokens: number | null };
export type LimitsSpec = { max_steps: number | null; timeout_s: number | null };
export type AgentSpec = {
  model: string | null;
  allowed_models: string[];
  instructions: string;
  tools: { mcp: McpRef[] };
  toolsets?: Toolsets;
  builtin_tools: BuiltinTools;
  context: ContextSpec;
  limits: LimitsSpec;
  human_in_the_loop: { ask_user: boolean };
  subagents: SubagentSpec[];
  skills: SkillRef[];
};

/** A skill an agent uses; `always_apply`: part of its instructions instead of read when needed. */
export type SkillRef = { name: string; always_apply: boolean };
export type SkillSource = "editor" | "upload" | "git" | "yaml" | "code" | "plugin";
export type Skill = {
  name: string;
  description: string;
  source: SkillSource;
  source_ref: { repo: string; ref: string; path: string; sha: string } | null;
  plugin_id: string | null;
  model_invocable: boolean;
  user_invocable: boolean;
  enabled: boolean;
  editable: boolean;
  stored: boolean;
  version: number;
  updated_at: string | null;
  used_by: string[];
  /** Git skills: synced automatically (null: only with Sync). */
  sync_interval: "hourly" | "daily" | null;
  /** The last sync (automatic or not) and why the last automatic one failed. */
  last_synced_at: string | null;
  last_sync_error: string | null;
};
export type SkillFileInfo = { path: string; size: number; is_binary: boolean };
export type SkillDetail = Skill & { files: SkillFileInfo[] };

export type AdminAgent = {
  name: string;
  title: string;
  description: string;
  starters: string[];
  kind: "builtin" | "langgraph";
  version: number;
  enabled: boolean;
  source: Source;
  editable: boolean;
  code_tools: string[];
  spec: AgentSpec | null;
  skills: SkillRef[];
  /** An agent declared in code: the servers and skills its code sets, and those an admin added. */
  code: { mcp: McpRef[]; skills: SkillRef[]; added_mcp: McpRef[]; added_skills: SkillRef[] } | null;
  /** What the agent uses that is missing or disabled. */
  warnings: string[];
  access: AgentAccess;
};

/** Who may use an agent: every user, or only these groups and users (admins use every agent). */
export type AgentAccess = { everyone: boolean; groups: string[]; users: string[] };
export type Group = { id: string; name: string; description: string; members: string[] };
export type Person = { id: string; name: string; email: string };
/** A group with its members' names and emails. */
export type GroupDetail = Omit<Group, "members"> & { members: Person[] };
/** An agent's access with names (as `GET /agents/{name}/access` returns it). */
export type NamedAccess = { everyone: boolean; groups: { id: string; name: string }[]; users: Person[] };

export type SubagentSpec = {
  name: string;
  description: string;
  instructions: string;
  model: string | null;
  tools: { mcp: McpRef[] };
  builtin_tools: BuiltinTools;
};

export type AgentInput = {
  name: string;
  title: string;
  description: string;
  starters: string[];
  enabled: boolean;
  model: string | null;
  allowed_models: string[];
  instructions: string;
  tools: { mcp: McpRef[] };
  toolsets: Toolsets;
  builtin_tools: BuiltinTools;
  context: ContextSpec;
  limits: LimitsSpec;
  human_in_the_loop: { ask_user: boolean };
  subagents: SubagentSpec[];
  skills: SkillRef[];
};

/** A plugin a catalog offers. */
export type PluginOffer = {
  name: string;
  description: string;
  version: string;
  author: string;
  servers: string[];
  skills: string[];
  /** Parts of the plugin Hargent does not use. */
  unused: string[];
  catalog: string;
  installed: string | null;
};
export type PluginChanges = { added: string[]; changed: string[]; removed: string[] };
export type Plugin = {
  name: string;
  description: string;
  version: string;
  author: string;
  catalog: string;
  enabled: boolean;
  servers: { name: string; enabled: boolean; values: { name: string; filled: boolean }[] }[];
  skills: { name: string; enabled: boolean }[];
  unused: string[];
  update: { version: string; changes: { servers: PluginChanges; skills: PluginChanges } } | null;
};

export type AdminUser = {
  id: string;
  email: string;
  name: string;
  admin: boolean;
  disabled: boolean;
  created_at: string;
  groups: { id: string; name: string }[];
};
export type UsageRow = {
  key: string;
  label: string;
  detail: string;
  runs: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  reasoning_tokens: number;
  cost: number | null;
};
export type ModelChoice = { ref: string; title: string };

const r = client.request.bind(client);
const enc = encodeURIComponent;

export type LoginMethodInfo = {
  name: string;
  kind: "redirect" | "credentials";
  title: string;
  issuer?: string;
  client_id?: string;
  scopes?: string[];
};

/** A skill found in a zip file or a repository: `exists` when a skill has its name, `error` when invalid. */
export type FoundSkill = { name: string; description: string; path: string; exists: boolean; error: string | null };
export type GitSource = { repo: string; ref: string; path: string; token: string | null };

async function zipRequest<T>(path: string, file: Blob): Promise<T> {
  const csrf = document.cookie.match(/(?:^|; )hargent_csrf=([^;]*)/)?.[1];
  const res = await fetch(path, {
    method: "POST",
    credentials: "include",
    headers: { "content-type": "application/zip", ...(csrf ? { "x-csrf-token": decodeURIComponent(csrf) } : {}) },
    body: file,
  });
  const json = await res.json().catch(() => ({}));
  if (!res.ok) throw new HargentApiError(res.status, json?.error?.code ?? "http_error", json?.error?.message ?? res.statusText);
  return json as T;
}

export type AdminSchedule = Schedule & { owner: Person };

export const admin = {
  schedules: async () => (await r<{ schedules: AdminSchedule[] }>("GET", "/api/admin/schedules")).schedules,
  /** Pause or resume anyone's schedule. */
  setScheduleActive: (id: string, active: boolean) => r("PATCH", `/api/admin/schedules/${enc(id)}`, { active }),

  loginMethods: async () => (await r<{ methods: LoginMethodInfo[] }>("GET", "/api/admin/login-methods")).methods,
  providers: async () => (await r<{ providers: Provider[] }>("GET", "/api/admin/models")).providers,
  modelChoices: async () => (await r<{ models: ModelChoice[] }>("GET", "/api/admin/models/choices")).models,
  testProvider: async (body: unknown) => (await r<{ models: string[] }>("POST", "/api/admin/models/test", body)).models,
  saveProvider: async (body: unknown, name?: string) =>
    name
      ? (await r<{ provider: Provider }>("PUT", `/api/admin/models/${enc(name)}`, body)).provider
      : (await r<{ provider: Provider }>("POST", "/api/admin/models", body)).provider,
  deleteProvider: (name: string) => r("DELETE", `/api/admin/models/${enc(name)}`),

  servers: async () => (await r<{ servers: McpServer[] }>("GET", "/api/admin/mcp-servers")).servers,
  /** Tools of a shared server; for a per-user one, a note on how users sign in. */
  testServer: (body: unknown) => r<{ tools: McpToolInfo[]; note?: string }>("POST", "/api/admin/mcp-servers/test", body),
  serverTools: async (name: string) =>
    (await r<{ tools: McpToolInfo[] }>("GET", `/api/admin/mcp-servers/${enc(name)}/tools`)).tools,
  saveServer: async (body: unknown, name?: string) =>
    name
      ? (await r<{ server: McpServer }>("PUT", `/api/admin/mcp-servers/${enc(name)}`, body)).server
      : (await r<{ server: McpServer }>("POST", "/api/admin/mcp-servers", body)).server,
  deleteServer: (name: string) => r("DELETE", `/api/admin/mcp-servers/${enc(name)}`),

  agents: async () => (await r<{ agents: AdminAgent[] }>("GET", "/api/admin/agents")).agents,
  agent: async (name: string) => (await r<{ agent: AdminAgent }>("GET", `/api/admin/agents/${enc(name)}`)).agent,
  saveAgent: async (body: AgentInput, name?: string) =>
    name
      ? (await r<{ agent: AdminAgent }>("PUT", `/api/admin/agents/${enc(name)}`, body)).agent
      : (await r<{ agent: AdminAgent }>("POST", "/api/admin/agents", body)).agent,
  deleteAgent: (name: string) => r("DELETE", `/api/admin/agents/${enc(name)}`),
  /** MCP servers and skills given to an agent declared in code, besides its own. */
  setAdditions: async (name: string, body: { mcp: McpRef[]; skills: SkillRef[] }) =>
    (await r<{ agent: AdminAgent }>("PUT", `/api/admin/agents/${enc(name)}/additions`, body)).agent,
  setAgentAccess: async (name: string, body: AgentAccess) =>
    (await r<{ agent: AdminAgent }>("PUT", `/api/admin/agents/${enc(name)}/access`, body)).agent,

  skills: async () => (await r<{ skills: Skill[] }>("GET", "/api/admin/skills")).skills,
  skill: async (name: string) => (await r<{ skill: SkillDetail }>("GET", `/api/admin/skills/${enc(name)}`)).skill,
  /** Written in the editor: files by path (`SKILL.md` included), as text. */
  /** Saving a skill writes `files`, deletes `remove` and keeps the other files. */
  saveSkill: async (files: Record<string, string>, name?: string, remove: string[] = []) =>
    name
      ? (await r<{ skill: SkillDetail }>("PUT", `/api/admin/skills/${enc(name)}`, { files, remove })).skill
      : (await r<{ skill: SkillDetail }>("POST", "/api/admin/skills", { files })).skill,
  setSkillEnabled: async (name: string, enabled: boolean) =>
    (await r<{ skill: SkillDetail }>("PUT", `/api/admin/skills/${enc(name)}/enabled`, { enabled })).skill,
  deleteSkill: (name: string) => r("DELETE", `/api/admin/skills/${enc(name)}`),
  /** The skills in a zip file (one skill, or several skill folders), to choose which to import. */
  previewZip: async (file: Blob) => (await zipRequest<{ skills: FoundSkill[] }>("/api/admin/skills/import/zip/preview", file)).skills,
  /** The skills `names` in the zip file. */
  uploadSkills: async (file: Blob, names: string[]) =>
    (await zipRequest<{ skills: SkillDetail[] }>(`/api/admin/skills/import/zip?${names.map((n) => `skill=${enc(n)}`).join("&")}`, file)).skills,
  /** The skills at `path` in a Git repository and the commit read, to choose which to import. */
  previewGit: (body: GitSource) => r<{ sha: string; skills: FoundSkill[] }>("POST", "/api/admin/skills/import/git/preview", body),
  /** The skills `skills` at `path` in a Git repository, from the commit `sha` a preview read. */
  importSkills: async (body: GitSource & { skills: string[]; sha: string }) =>
    (await r<{ skills: SkillDetail[] }>("POST", "/api/admin/skills/import/git", body)).skills,
  setSkillSyncInterval: async (name: string, interval: "hourly" | "daily" | null) =>
    (await r<{ skill: SkillDetail }>("PUT", `/api/admin/skills/${enc(name)}/sync-interval`, { interval })).skill,
  syncSkill: (name: string) => r<{ skill: SkillDetail; changed: boolean }>("POST", `/api/admin/skills/${enc(name)}/sync`),
  skillFile: async (name: string, path: string) => {
    const res = await fetch(`/api/admin/skills/${enc(name)}/files/${path.split("/").map(enc).join("/")}`, { credentials: "same-origin" });
    if (!res.ok) throw new Error(`Cannot read ${path} (${res.status})`);
    return res.text();
  },

  plugins: async () => (await r<{ plugins: Plugin[] }>("GET", "/api/admin/plugins")).plugins,
  pluginCatalog: () =>
    r<{ plugins: PluginOffer[]; errors: { catalog: string; plugin: string; message: string }[] }>("GET", "/api/admin/plugins/catalog"),
  installPlugin: async (name: string) => (await r<{ plugin: Plugin }>("POST", "/api/admin/plugins/install", { name })).plugin,
  updatePlugin: async (name: string) => (await r<{ plugin: Plugin }>("POST", `/api/admin/plugins/${enc(name)}/update`)).plugin,
  setPluginEnabled: async (name: string, enabled: boolean) =>
    (await r<{ plugin: Plugin }>("PUT", `/api/admin/plugins/${enc(name)}/enabled`, { enabled })).plugin,
  /** Values for the plugin's ${VAR}s; an empty value keeps the stored one. */
  setPluginValues: async (name: string, values: Record<string, string>) =>
    (await r<{ plugin: Plugin }>("PUT", `/api/admin/plugins/${enc(name)}/values`, { values })).plugin,
  uninstallPlugin: (name: string) => r("DELETE", `/api/admin/plugins/${enc(name)}`),

  groups: async () => (await r<{ groups: Group[] }>("GET", "/api/admin/groups")).groups,
  searchGroups: async (q: string, limit = 20) =>
    (await r<{ groups: Group[] }>("GET", `/api/admin/groups?q=${enc(q)}&limit=${limit}`)).groups,
  group: async (id: string) => (await r<{ group: GroupDetail }>("GET", `/api/admin/groups/${enc(id)}`)).group,
  searchUsers: async (q: string, limit = 20) =>
    (await r<{ users: AdminUser[] }>("GET", `/api/admin/users?q=${enc(q)}&limit=${limit}`)).users,
  agentAccess: async (name: string) =>
    (await r<{ access: NamedAccess }>("GET", `/api/admin/agents/${enc(name)}/access`)).access,
  saveGroup: async (body: Omit<Group, "id">, id?: string) =>
    id
      ? (await r<{ group: Group }>("PUT", `/api/admin/groups/${enc(id)}`, body)).group
      : (await r<{ group: Group }>("POST", "/api/admin/groups", body)).group,
  deleteGroup: (id: string) => r("DELETE", `/api/admin/groups/${enc(id)}`),

  usage: async (groupBy: string, days: number) =>
    (await r<{ rows: UsageRow[] }>("GET", `/api/admin/usage?group_by=${groupBy}&days=${days}`)).rows,

  users: async () => (await r<{ users: AdminUser[] }>("GET", "/api/admin/users")).users,
  createUser: async (body: unknown) => (await r<{ user: AdminUser }>("POST", "/api/admin/users", body)).user,
  updateUser: async (id: string, body: unknown) =>
    (await r<{ user: AdminUser }>("PATCH", `/api/admin/users/${enc(id)}`, body)).user,
};
