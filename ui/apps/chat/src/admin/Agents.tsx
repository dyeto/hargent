import { useEffect, useState } from "react";
import { confirmAction } from "../lib/confirm";
import { go } from "../lib/router";
import { AgentAccess } from "./Access";
import { AgentSkills } from "./AgentSkills";
import {
  admin,
  type AdminAgent,
  type AgentInput,
  type McpRef,
  type McpServer,
  type McpToolInfo,
  type ModelChoice,
  type SkillRef,
  type SubagentSpec,
  type Toolsets,
} from "./api";
import {
  AddButton,
  Badge,
  danger,
  ErrorText,
  Field,
  input,
  List,
  message,
  PageHeader,
  primary,
  ReadOnlyNotice,
  secondary,
  Row,
  Section,
  select,
  SourceBadge,
  StringList,
  Tabs,
  Toggle,
  ToolTags,
} from "./ui";

const EMPTY: AgentInput = {
  name: "",
  title: "",
  description: "",
  starters: [],
  enabled: true,
  model: null,
  allowed_models: [],
  instructions: "You are a helpful assistant.",
  tools: { mcp: [] },
  toolsets: "auto",
  builtin_tools: { todos: true, files: true },
  context: { large_result_tokens: null },
  limits: { max_steps: null, timeout_s: null },
  human_in_the_loop: { ask_user: false },
  subagents: [],
  skills: [],
};

const NEW_SUBAGENT: SubagentSpec = {
  name: "",
  description: "",
  instructions: "",
  model: null,
  tools: { mcp: [] },
  builtin_tools: { todos: true, files: true },
};

export function AgentList() {
  const [agents, setAgents] = useState<AdminAgent[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    admin.agents().then(setAgents, (e) => setError(message(e)));
  }, []);
  return (
    <>
      <PageHeader title="Agents" action={<AddButton label="Add agent" to="/settings/agents/new" />} />
      <ErrorText error={error} />
      {agents && (
        <List empty="No agents yet.">
          {agents.map((a) => (
            <Row
              key={a.name}
              onClick={() => go(`/settings/agents/${encodeURIComponent(a.name)}`)}
              title={a.title || a.name}
              badges={
                <>
                  <SourceBadge source={a.source} />
                  {a.kind === "langgraph" && <Badge>LangGraph</Badge>}
                  {!a.enabled && <Badge tone="red">Disabled</Badge>}
                  {!a.access.everyone && <Badge tone="amber">Restricted</Badge>}
                </>
              }
              meta={`${a.name} · version ${a.version}${a.spec?.model ? ` · ${a.spec.model}` : ""}`}
            />
          ))}
        </List>
      )}
    </>
  );
}

function toInput(a: AdminAgent): AgentInput {
  const spec = a.spec ?? EMPTY;
  return {
    name: a.name,
    title: a.title,
    description: a.description,
    starters: a.starters,
    enabled: a.enabled,
    model: spec.model,
    allowed_models: spec.allowed_models,
    instructions: spec.instructions,
    tools: { mcp: spec.tools.mcp },
    toolsets: spec.toolsets ?? "auto",
    builtin_tools: spec.builtin_tools,
    context: spec.context ?? EMPTY.context,
    limits: spec.limits ?? EMPTY.limits,
    human_in_the_loop: spec.human_in_the_loop ?? EMPTY.human_in_the_loop,
    subagents: spec.subagents ?? [],
    skills: a.skills,
  };
}

const TABS = [
  { id: "agent", label: "Agent" },
  { id: "models", label: "Models" },
  { id: "tools", label: "Tools" },
  { id: "skills", label: "Skills" },
  { id: "subagents", label: "Subagents" },
  { id: "access", label: "Access" },
] as const;
type Tab = (typeof TABS)[number]["id"];

export function AgentForm({ name }: { name?: string }) {
  const [tab, setTab] = useState<Tab>("agent");
  const [current, setCurrent] = useState<AdminAgent | null>(null);
  const [form, setForm] = useState<AgentInput>(EMPTY);
  const [servers, setServers] = useState<McpServer[]>([]);
  const [choices, setChoices] = useState<ModelChoice[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    admin.servers().then(setServers, () => {});
    admin.modelChoices().then(setChoices, () => {});
    if (name)
      admin.agent(name).then((a) => {
        setCurrent(a);
        setForm(toInput(a));
      }, (e) => setError(message(e)));
  }, [name]);

  const readOnly = current ? !current.editable : false;
  const update = (patch: Partial<AgentInput>) => setForm({ ...form, ...patch });
  const refOf = (server: string) => form.tools.mcp.find((r) => r.server === server);
  const setRef = (server: string, ref: McpRef | null) =>
    update({
      tools: {
        mcp: ref
          ? refOf(server)
            ? form.tools.mcp.map((r) => (r.server === server ? ref : r))
            : [...form.tools.mcp, ref]
          : form.tools.mcp.filter((r) => r.server !== server),
      },
    });
  const filesOn = form.builtin_tools.files === true;
  const todosOn = form.builtin_tools.todos === true || (Array.isArray(form.builtin_tools.todos) && form.builtin_tools.todos.length > 0);

  const save = async () => {
    setBusy(true);
    setError(null);
    setSaved(null);
    try {
      const body = {
        ...form,
        model: form.model || null,
        starters: form.starters.filter((s) => s.trim()),
        allowed_models: form.allowed_models.filter((s) => s.trim()),
      };
      const agent = await admin.saveAgent(body, name);
      if (!name) return go(`/settings/agents/${encodeURIComponent(agent.name)}`);
      setCurrent(agent);
      setForm(toInput(agent));
      setSaved(agent.version !== current?.version ? `Saved: version ${agent.version} published.` : "Saved.");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  if (current?.kind === "langgraph")
    return (
      <>
        <PageHeader title={current.title || current.name} back="/settings/agents" />
        <ReadOnlyNotice source={current.source} agent />
        <p className="mb-4 text-sm text-zinc-600">
          A LangGraph graph written in code. Its models and code are set in code; MCP servers and skills can be added here (the graph gets them in
          deps.tools and deps.skills).
        </p>
        <Warnings warnings={current.warnings} />
        <div className="mb-4 space-y-4">
          <Section title="MCP servers">
            <AddedServers agent={current} servers={servers} pin={false} onSaved={setCurrent} />
          </Section>
          <Section title="Skills">
            <AddedSkills agent={current} onSaved={setCurrent} />
          </Section>
        </div>
        <AgentAccess agent={current} onSaved={setCurrent} />
      </>
    );

  return (
    <>
      <PageHeader title={name ? current?.title || name : "New agent"} back="/settings/agents">
        {current && <p className="mt-1 text-sm text-zinc-500">Version {current.version}. Saving a changed configuration publishes a new version; conversations move to it with "Use latest version".</p>}
      </PageHeader>
      {current && <ReadOnlyNotice source={current.source} agent />}
      {current && <Warnings warnings={current.warnings} />}
      <datalist id="model-choices">
        {choices.map((c) => (
          <option key={c.ref} value={c.ref}>
            {c.title}
          </option>
        ))}
      </datalist>
      <div className="space-y-4">
        <Tabs tabs={current ? TABS : TABS.filter((t) => t.id !== "access")} value={tab} onChange={setTab} />
        {tab === "access" && current && <AgentAccess agent={current} onSaved={setCurrent} />}
        {tab === "agent" && (
        <Section title="Agent">
          <Field label="Name" hint="Lowercase letters, digits, - and _; cannot change later">
            <input className={input} value={form.name} disabled={!!name} onChange={(e) => update({ name: e.target.value })} placeholder="support" />
          </Field>
          <Field label="Title" hint="Shown in the agent selector">
            <input className={input} value={form.title} disabled={readOnly} onChange={(e) => update({ title: e.target.value })} />
          </Field>
          <Field label="Description">
            <input className={input} value={form.description} disabled={readOnly} onChange={(e) => update({ description: e.target.value })} />
          </Field>
          <Field label="Instructions">
            <textarea className={`${input} min-h-32`} value={form.instructions} disabled={readOnly} onChange={(e) => update({ instructions: e.target.value })} />
          </Field>
          <Field label="Suggested prompts" hint="Shown on the new-conversation screen">
            <StringList values={form.starters} onChange={(starters) => update({ starters })} disabled={readOnly} />
          </Field>
          <Toggle label="Enabled" hint="Disabled agents are hidden from new conversations; existing ones keep working." checked={form.enabled} disabled={readOnly} onChange={(enabled) => update({ enabled })} />
        </Section>
        )}

        {tab === "models" && (
        <Section title="Models">
          <Field label="Default model" hint="Empty: the server's default model (HARGENT_DEFAULT_MODEL)">
            <input className={input} list="model-choices" value={form.model ?? ""} disabled={readOnly} onChange={(e) => update({ model: e.target.value || null })} placeholder="provider:model" />
          </Field>
          <Field label="Other models users can pick" hint="Shown in the model selector of the message box">
            <StringList values={form.allowed_models} onChange={(allowed_models) => update({ allowed_models })} disabled={readOnly} listId="model-choices" placeholder="provider:model" />
          </Field>
        </Section>
        )}

        {tab === "tools" && (
        <Section title="Tools">
          {servers.length === 0 && <p className="text-xs text-zinc-500">No MCP servers yet.</p>}
          {servers.length > 0 && (
            <Field
              label="Load tools when needed"
              hint="The agent sees each server's name and description, and loads its tools when a task needs them. Automatic: once the servers' tools are many."
            >
              <select className={select} value={form.toolsets} disabled={readOnly} onChange={(e) => update({ toolsets: e.target.value as Toolsets })}>
                <option value="auto">Automatic</option>
                <option value="on">Always</option>
                <option value="off">Never</option>
              </select>
            </Field>
          )}
          {current?.code ? (
            <AddedServers agent={current} servers={servers} pin={form.toolsets !== "off"} onSaved={setCurrent} />
          ) : (
            servers.map((s) => (
              <ServerTools key={s.name} server={s} value={refOf(s.name)} disabled={readOnly} pin={form.toolsets !== "off"} onChange={(ref) => setRef(s.name, ref)} />
            ))
          )}
          {current && current.code_tools.length > 0 && <p className="text-xs text-zinc-500">Python tools from code: {current.code_tools.join(", ")}</p>}
          <div className="space-y-2 border-t border-zinc-100 pt-3">
            <Toggle
              label="Questions to the user"
              hint="ask_user: the agent asks when it needs information or a decision, and waits for the answer."
              checked={form.human_in_the_loop.ask_user}
              disabled={readOnly}
              onChange={(on) => update({ human_in_the_loop: { ask_user: on } })}
            />
            <Toggle label="Todo list" hint="write_todos" checked={todosOn} disabled={readOnly} onChange={(on) => update({ builtin_tools: { ...form.builtin_tools, todos: on } })} />
            <Toggle
              label="File tools"
              hint="ls, read_file, write_file, edit_file, delete, glob, grep. Off: read_file only (large tool results are stored as files)."
              checked={filesOn}
              disabled={readOnly}
              onChange={(on) => update({ builtin_tools: { ...form.builtin_tools, files: on ? true : ["read_file"] } })}
            />
            <Toggle
              label="Schedules"
              hint="create_schedule, list_schedules, update_schedule: users make and change (pause, resume) their schedules by asking this agent. Creating and changing ask for approval."
              checked={form.builtin_tools.schedules === true || (Array.isArray(form.builtin_tools.schedules) && form.builtin_tools.schedules.length > 0)}
              disabled={readOnly}
              onChange={(on) => update({ builtin_tools: { ...form.builtin_tools, schedules: on } })}
            />
          </div>
          <Field
            label="Large tool results"
            hint="Results longer than this many tokens are stored as files: the model sees a preview and reads the rest. Empty: the server default; 0: never."
          >
            <input
              className={input}
              type="number"
              min={0}
              placeholder="Server default"
              value={form.context.large_result_tokens ?? ""}
              disabled={readOnly}
              onChange={(e) => update({ context: { large_result_tokens: e.target.value === "" ? null : Number(e.target.value) } })}
            />
          </Field>
        </Section>
        )}

        {tab === "skills" && (
        <Section title="Skills">
          <p className="text-xs text-zinc-500">
            The agent reads a skill when a task calls for it. <i>Always apply</i>: the skill is part of its instructions on every run.
          </p>
          {current?.code ? (
            <AddedSkills agent={current} onSaved={setCurrent} />
          ) : (
            <AgentSkills value={form.skills} disabled={readOnly} onChange={(skills) => update({ skills })} />
          )}
        </Section>
        )}

        {tab === "subagents" && (
        <Section title="Subagents">
          <p className="text-xs text-zinc-500">
            Helpers the agent hands tasks to: each works in its own context, with its own tools, and returns one answer.
          </p>
          {form.subagents.map((sub, i) => (
            <SubagentFields
              key={i}
              value={sub}
              servers={servers}
              disabled={readOnly}
              onChange={(next) => update({ subagents: form.subagents.map((s, j) => (j === i ? next : s)) })}
              onRemove={() => update({ subagents: form.subagents.filter((_, j) => j !== i) })}
            />
          ))}
          {!readOnly && (
            <button className={secondary} onClick={() => update({ subagents: [...form.subagents, NEW_SUBAGENT] })}>
              Add subagent
            </button>
          )}
        </Section>
        )}

        {tab === "agent" && (
        <Section title="Limits">
          <p className="text-xs text-zinc-500">A run that reaches a limit stops with a message in the chat. Empty: the server default.</p>
          <div className="flex gap-3">
            <Field label="Steps per run">
              <input
                className={input}
                type="number"
                min={1}
                placeholder="Server default"
                value={form.limits.max_steps ?? ""}
                disabled={readOnly}
                onChange={(e) => update({ limits: { ...form.limits, max_steps: e.target.value === "" ? null : Number(e.target.value) } })}
              />
            </Field>
            <Field label="Time per run (seconds)">
              <input
                className={input}
                type="number"
                min={1}
                placeholder="Server default"
                value={form.limits.timeout_s ?? ""}
                disabled={readOnly}
                onChange={(e) => update({ limits: { ...form.limits, timeout_s: e.target.value === "" ? null : Number(e.target.value) } })}
              />
            </Field>
          </div>
        </Section>
        )}

        <ErrorText error={error} />
        {saved && <p className="text-sm text-emerald-700">{saved}</p>}
        {!readOnly && tab !== "access" && (
          <div className="flex justify-between">
            <button className={primary} disabled={busy || !form.name} onClick={save}>
              {name ? "Save" : "Create agent"}
            </button>
            {name && (
              <button
                className={danger}
                disabled={busy}
                onClick={async () => {
                  if (!(await confirmAction({ title: `Delete agent '${name}'?`, action: "Delete" }))) return;
                  try {
                    await admin.deleteAgent(name);
                    go("/settings/agents");
                  } catch (e) {
                    setError(message(e));
                  }
                }}
              >
                Delete
              </button>
            )}
          </div>
        )}
      </div>
    </>
  );
}

/** One subagent in the agent form. */
function SubagentFields(props: {
  value: SubagentSpec;
  servers: McpServer[];
  disabled: boolean;
  onChange: (value: SubagentSpec) => void;
  onRemove: () => void;
}) {
  const { value, disabled } = props;
  const set = (patch: Partial<SubagentSpec>) => props.onChange({ ...value, ...patch });
  const refOf = (server: string) => value.tools.mcp.find((r) => r.server === server);
  const setRef = (server: string, ref: McpRef | null) => {
    const others = value.tools.mcp.filter((r) => r.server !== server);
    set({ tools: { mcp: ref ? (refOf(server) ? value.tools.mcp.map((r) => (r.server === server ? ref : r)) : [...others, ref]) : others } });
  };
  return (
    <div className="space-y-3 rounded-lg border border-zinc-200 p-3">
      <div className="grid grid-cols-2 gap-3">
        <Field label="Name" hint="Lowercase letters, digits, - and _">
          <input className={input} value={value.name} disabled={disabled} onChange={(e) => set({ name: e.target.value })} placeholder="researcher" />
        </Field>
        <Field label="Model" hint="Empty: the conversation's model">
          <input className={input} list="model-choices" value={value.model ?? ""} disabled={disabled} onChange={(e) => set({ model: e.target.value || null })} placeholder="provider:model" />
        </Field>
      </div>
      <Field label="Description" hint="Tells the agent when to hand it a task">
        <input className={input} value={value.description} disabled={disabled} onChange={(e) => set({ description: e.target.value })} />
      </Field>
      <Field label="Instructions">
        <textarea className={`${input} min-h-20`} value={value.instructions} disabled={disabled} onChange={(e) => set({ instructions: e.target.value })} />
      </Field>
      {props.servers.map((s) => (
        <ServerTools key={s.name} server={s} value={refOf(s.name)} disabled={disabled} onChange={(ref) => setRef(s.name, ref)} />
      ))}
      <Toggle
        label="File tools"
        hint="Off: read_file only."
        checked={value.builtin_tools.files === true}
        disabled={disabled}
        onChange={(on) => set({ builtin_tools: { ...value.builtin_tools, files: on ? true : ["read_file"] } })}
      />
      {!disabled && (
        <button className={`${danger} text-xs`} onClick={props.onRemove}>
          Remove subagent
        </button>
      )}
    </div>
  );
}

/** One MCP server in the agent form: used or not, all tools or the checked ones; with `pin`, the tools
 * always loaded when the agent loads tools when needed. */
function ServerTools(props: {
  server: McpServer;
  value: McpRef | undefined;
  disabled: boolean;
  note?: string;
  pin?: boolean;
  onChange: (ref: McpRef | null) => void;
}) {
  const { server, value } = props;
  const [tools, setTools] = useState<McpToolInfo[] | null>(null);
  const all = !value || value.include.includes("*");
  const pinned = value?.always_load ?? [];

  useEffect(() => {
    if (value && (!all || props.pin) && tools === null) admin.serverTools(server.name).then(setTools, () => setTools([]));
  }, [value, all, props.pin, tools, server.name]);

  const ref = (include: string[], always_load: string[] = pinned): McpRef => ({
    server: server.name,
    include,
    exclude: value?.exclude ?? [],
    approval: value?.approval ?? null,
    always_load,
  });
  return (
    <div className="rounded-lg border border-zinc-200 p-3">
      <Toggle
        label={server.title || server.name}
        hint={props.note ? `${server.name} · ${props.note}` : server.name}
        checked={!!value}
        disabled={props.disabled}
        onChange={(on) => props.onChange(on ? ref(["*"]) : null)}
      />
      {value && (
        <div className="mt-2 ml-6 space-y-1 text-sm">
          <label className="flex items-center gap-2">
            <input type="radio" className="accent-zinc-900" checked={all} disabled={props.disabled} onChange={() => props.onChange(ref(["*"]))} />
            All tools
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" className="accent-zinc-900" checked={!all} disabled={props.disabled} onChange={() => props.onChange(ref([]))} />
            Only these tools
          </label>
          {!all &&
            (tools === null ? (
              <p className="text-xs text-zinc-500">Loading tools…</p>
            ) : (
              <div className="ml-6 space-y-1">
                {tools.map((t) => (
                  <label key={t.name} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      className="size-4 accent-zinc-900"
                      checked={value.include.includes(t.name)}
                      disabled={props.disabled}
                      onChange={(e) =>
                        props.onChange(ref(e.target.checked ? [...value.include, t.name] : value.include.filter((n) => n !== t.name)))
                      }
                    />
                    <span>{t.title || t.name}</span>
                    <ToolTags tags={t.tags} />
                  </label>
                ))}
              </div>
            ))}
          {props.pin && (
            <details className="pt-1">
              <summary className="cursor-pointer text-zinc-600">Always loaded{pinned.length > 0 ? `: ${pinned.join(", ")}` : ""}</summary>
              <p className="my-1 text-xs text-zinc-500">Sent to the agent from the start; the server's other tools are loaded when needed.</p>
              {tools === null ? (
                <p className="text-xs text-zinc-500">Loading tools…</p>
              ) : tools.length === 0 ? (
                <p className="text-xs text-zinc-500">Its tools are listed once someone connects.</p>
              ) : (
                <div className="ml-6 space-y-1">
                  {tools
                    .filter((t) => all || value.include.includes(t.name))
                    .map((t) => (
                      <label key={t.name} className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          className="size-4 accent-zinc-900"
                          checked={pinned.includes(t.name)}
                          disabled={props.disabled}
                          onChange={(e) => props.onChange(ref(value.include, e.target.checked ? [...pinned, t.name] : pinned.filter((n) => n !== t.name)))}
                        />
                        <span>{t.title || t.name}</span>
                      </label>
                    ))}
                </div>
              )}
            </details>
          )}
        </div>
      )}
    </div>
  );
}

/** The MCP servers of an agent declared in code: its code's stay as they are; others can be added. */
function AddedServers({ agent, servers, pin, onSaved }: { agent: AdminAgent; servers: McpServer[]; pin: boolean; onSaved: (a: AdminAgent) => void }) {
  const code = agent.code!;
  const [added, setAdded] = useState<McpRef[]>(code.added_mcp);
  const own = (name: string) => code.mcp.find((r) => r.server === name);
  const set = (server: string, ref: McpRef | null) =>
    setAdded(ref ? [...added.filter((r) => r.server !== server), ref] : added.filter((r) => r.server !== server));
  return (
    <div className="space-y-3">
      {servers.map((s) =>
        own(s.name) ? (
          <ServerTools key={s.name} server={s} value={own(s.name)} disabled note="set in code" pin={pin} onChange={() => {}} />
        ) : (
          <ServerTools key={s.name} server={s} value={added.find((r) => r.server === s.name)} disabled={false} pin={pin} onChange={(ref) => set(s.name, ref)} />
        ),
      )}
      <SaveAdditions changed={JSON.stringify(added) !== JSON.stringify(code.added_mcp)} save={() => admin.setAdditions(agent.name, { mcp: added, skills: code.added_skills })} onSaved={onSaved} />
    </div>
  );
}

/** The skills of an agent declared in code: its code's stay as they are; others can be added. */
function AddedSkills({ agent, onSaved }: { agent: AdminAgent; onSaved: (a: AdminAgent) => void }) {
  const code = agent.code!;
  const [added, setAdded] = useState<SkillRef[]>(code.added_skills);
  return (
    <div className="space-y-3">
      {code.skills.length > 0 && (
        <div className="space-y-1">
          <p className="text-xs font-medium text-zinc-500">Set in code</p>
          <AgentSkills value={code.skills} disabled onChange={() => {}} />
        </div>
      )}
      <div className="space-y-1">
        <p className="text-xs font-medium text-zinc-500">Added here</p>
        <AgentSkills value={added} exclude={code.skills.map((s) => s.name)} onChange={setAdded} />
      </div>
      <SaveAdditions changed={JSON.stringify(added) !== JSON.stringify(code.added_skills)} save={() => admin.setAdditions(agent.name, { mcp: code.added_mcp, skills: added })} onSaved={onSaved} />
    </div>
  );
}

function SaveAdditions(props: { changed: boolean; save: () => Promise<AdminAgent>; onSaved: (a: AdminAgent) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      props.onSaved(await props.save());
      setSaved(true);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="flex items-center justify-end gap-3">
      <ErrorText error={error} />
      {saved && !props.changed && <span className="text-sm text-emerald-700">Saved: used from the next message.</span>}
      <button className={primary} disabled={busy || !props.changed} onClick={run}>
        {busy ? "Saving…" : "Save"}
      </button>
    </div>
  );
}

function Warnings({ warnings }: { warnings: string[] }) {
  if (warnings.length === 0) return null;
  return (
    <div className="mb-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900" role="status">
      {warnings.map((w) => (
        <p key={w}>{w}</p>
      ))}
    </div>
  );
}
