import { HargentApiError, type AgentInfo, type Schedule, type ScheduleInput, type ScheduleTime } from "@hargent/react";
import { Clock, MessageSquarePlus, Pause, Pencil, Play, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Badge, ErrorText, Field, input, List, message, PageHeader, primary, secondary, select, Toggle } from "../admin/ui";
import { client } from "../client";
import { confirmAction } from "../lib/confirm";
import { go } from "../lib/router";

const BROWSER_ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone;
const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const icon = "rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 disabled:opacity-40";

/** A time in the schedule's zone, with the zone when it is not the browser's. */
export function formatTime(iso: string | null, zone: string): string {
  if (!iso) return "—";
  const text = new Date(iso).toLocaleString(undefined, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: zone,
  });
  return zone === BROWSER_ZONE ? text : `${text} (${zone})`;
}

/** Scheduled: `/schedules`, `/schedules/new`, `/schedules/<id>`, `/schedules/<id>/edit`. */
export function Schedules(props: {
  path: string;
  agents: AgentInfo[];
  onOpenChat: (id: string) => void;
  /** *Describe it*: a new chat with this agent, "Create a schedule: " in its message box. */
  onDescribe: (agent: string) => void;
}) {
  const { path, agents, onOpenChat } = props;
  const [, , id, action] = path.split("/").map(decodeURIComponent);
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto w-full max-w-3xl px-6 pt-14 pb-8">
        {!id ? (
          <ScheduleList agents={agents} onOpenChat={onOpenChat} onDescribe={props.onDescribe} />
        ) : id === "new" ? (
          <ScheduleForm agents={agents} />
        ) : action === "edit" ? (
          <ScheduleForm key={id} id={id} agents={agents} />
        ) : (
          <SchedulePage key={id} id={id} agents={agents} onOpenChat={onOpenChat} />
        )}
      </div>
    </div>
  );
}

const agentTitle = (agents: AgentInfo[], name: string) => agents.find((a) => a.name === name)?.title || name;
const modelTitle = (agents: AgentInfo[], agent: string, ref: string) =>
  agents.find((a) => a.name === agent)?.allowed_models.find((m) => m.ref === ref)?.title || ref;

function StatusBadge({ s }: { s: Schedule }) {
  return s.status === "active" ? <Badge tone="green">Active</Badge> : <Badge tone={s.paused_reason ? "amber" : "zinc"}>Paused</Badge>;
}

function useActions(onOpenChat: (id: string) => void, reload: () => unknown, setError: (e: string | null) => void) {
  return {
    runNow: async (s: Schedule) => {
      try {
        onOpenChat((await client.runSchedule(s.id)).thread_id);
      } catch (e) {
        setError(message(e));
      }
    },
    remove: async (s: Schedule) => {
      if (!(await confirmAction({ title: `Delete the schedule '${s.name}'?`, message: "Its chats stay.", action: "Delete" }))) return false;
      try {
        await client.deleteSchedule(s.id);
        await reload();
        return true;
      } catch (e) {
        setError(message(e));
        return false;
      }
    },
    setActive: async (s: Schedule, active: boolean) => {
      try {
        await client.updateSchedule(s.id, { active });
        await reload();
      } catch (e) {
        setError(message(e));
      }
    },
  };
}

function ScheduleList(props: { agents: AgentInfo[]; onOpenChat: (id: string) => void; onDescribe: (agent: string) => void }) {
  const { agents, onOpenChat } = props;
  const describer = agents.find((a) => a.schedules);
  const [schedules, setSchedules] = useState<Schedule[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => client.schedules().then(setSchedules, (e) => setError(message(e))), []);
  useEffect(() => {
    void reload();
  }, [reload]);
  const act = useActions(onOpenChat, reload, setError);

  return (
    <>
      <PageHeader
        title="Scheduled"
        action={
          <div className="flex gap-2">
            {describer && (
              <button
                className={`${secondary} flex items-center gap-1`}
                title={`Describe the schedule to ${describer.title || describer.name} in a new chat`}
                onClick={() => props.onDescribe(describer.name)}
              >
                <MessageSquarePlus className="size-4" /> Describe it
              </button>
            )}
            <button className={`${primary} flex items-center gap-1`} onClick={() => go("/schedules/new")}>
              <Plus className="size-4" /> New schedule
            </button>
          </div>
        }
      >
        <p className="mt-1 text-sm text-zinc-500">Tasks an agent runs for you at set times. Each run starts a new chat.</p>
      </PageHeader>
      <ErrorText error={error} />
      {schedules && (
        <List empty="No schedules yet.">
          {schedules.map((s) => (
            <div key={s.id} className="flex cursor-pointer items-center gap-3 px-4 py-3 hover:bg-zinc-50" onClick={() => go(`/schedules/${s.id}`)}>
              <Clock className="size-4 shrink-0 text-zinc-400" />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2 text-sm font-medium">
                  <span className="truncate">{s.name}</span>
                  <StatusBadge s={s} />
                </div>
                <div className="mt-0.5 truncate text-xs text-zinc-500">
                  {s.when} · {agentTitle(agents, s.agent)} ·{" "}
                  {s.status === "active" ? `next ${formatTime(s.next_run_at, s.timezone)}` : s.paused_reason || "paused"}
                </div>
              </div>
              <div className="flex shrink-0" onClick={(e) => e.stopPropagation()}>
                <button className={icon} aria-label={`Run ${s.name} now`} title="Run now" onClick={() => act.runNow(s)}>
                  <Play className="size-4" />
                </button>
                <button className={icon} aria-label={`Edit ${s.name}`} title="Edit" onClick={() => go(`/schedules/${s.id}/edit`)}>
                  <Pencil className="size-4" />
                </button>
                <button className={`${icon} hover:text-red-700`} aria-label={`Delete ${s.name}`} title="Delete" onClick={() => act.remove(s)}>
                  <Trash2 className="size-4" />
                </button>
              </div>
            </div>
          ))}
        </List>
      )}
    </>
  );
}

function SchedulePage({ id, agents, onOpenChat }: { id: string; agents: AgentInfo[]; onOpenChat: (id: string) => void }) {
  const [schedule, setSchedule] = useState<Schedule | null>(null);
  const [times, setTimes] = useState<ScheduleTime[]>([]);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(async () => {
    try {
      const [s, t] = await Promise.all([client.schedule(id), client.scheduleTimes(id)]);
      setSchedule(s);
      setTimes(t);
    } catch (e) {
      setError(message(e));
    }
  }, [id]);
  useEffect(() => {
    void reload();
  }, [reload]);
  const act = useActions(onOpenChat, reload, setError);
  if (!schedule) return <ErrorText error={error} />;
  const s = schedule;

  return (
    <>
      <PageHeader
        title={s.name}
        back="/schedules"
        action={
          <div className="flex gap-2">
            <button className={`${secondary} flex items-center gap-1`} onClick={() => act.runNow(s)}>
              <Play className="size-4" /> Run now
            </button>
            <button className={`${secondary} flex items-center gap-1`} onClick={() => act.setActive(s, s.status !== "active")}>
              {s.status === "active" ? <Pause className="size-4" /> : <Play className="size-4" />}
              {s.status === "active" ? "Pause" : "Resume"}
            </button>
            <button className={`${secondary} flex items-center gap-1`} onClick={() => go(`/schedules/${s.id}/edit`)}>
              <Pencil className="size-4" /> Edit
            </button>
            <button
              className={`${secondary} text-red-700`}
              aria-label="Delete schedule"
              onClick={async () => (await act.remove(s)) && go("/schedules")}
            >
              <Trash2 className="size-4" />
            </button>
          </div>
        }
      />
      <ErrorText error={error} />
      <dl className="mb-6 grid grid-cols-[8rem_1fr] gap-x-4 gap-y-2 rounded-xl border border-zinc-200 bg-white p-4 text-sm">
        <dt className="text-zinc-500">Status</dt>
        <dd className="flex items-center gap-2">
          <StatusBadge s={s} /> {s.paused_reason && <span className="text-zinc-600">{s.paused_reason}</span>}
        </dd>
        <dt className="text-zinc-500">When</dt>
        <dd>
          {s.when} <span className="text-zinc-500">({s.timezone})</span>
        </dd>
        <dt className="text-zinc-500">Next run</dt>
        <dd>{s.status === "active" ? formatTime(s.next_run_at, s.timezone) : "—"}</dd>
        <dt className="text-zinc-500">Agent</dt>
        <dd>{agentTitle(agents, s.agent)}</dd>
        {s.model && (
          <>
            <dt className="text-zinc-500">Model</dt>
            <dd>{modelTitle(agents, s.agent, s.model)}</dd>
          </>
        )}
        <dt className="text-zinc-500">Task</dt>
        <dd className="whitespace-pre-wrap">{s.task}</dd>
      </dl>
      <h2 className="mb-2 text-sm font-semibold">Recent runs</h2>
      <List empty="No runs yet.">
        {times.map((t) => (
          <div key={t.id} className="flex items-center gap-3 px-4 py-2.5 text-sm">
            <span className="w-48 shrink-0 text-zinc-600">{formatTime(t.scheduled_for, s.timezone)}</span>
            {t.status === "triggered" ? (
              t.thread_id && t.thread_title ? (
                <button className="truncate text-left hover:underline" onClick={() => onOpenChat(t.thread_id!)}>
                  {t.thread_title}
                </button>
              ) : (
                <span className="text-zinc-400">Chat deleted</span>
              )
            ) : (
              <>
                <Badge tone={t.status === "failed" ? "red" : "zinc"}>{t.status === "failed" ? "Failed" : "Skipped"}</Badge>
                <span className="truncate text-zinc-600">{t.error}</span>
              </>
            )}
          </div>
        ))}
      </List>
    </>
  );
}

type Preset = "daily" | "weekdays" | "weekly" | "hourly" | "custom";

/** The form's choice for a cron: a preset with its time and day, or a custom expression. */
function presetOf(cron: string): { preset: Preset; time: string; day: number } {
  const [minute, hour, dom, month, dow] = cron.trim().split(/\s+/);
  const time = (h: string, m: string) => `${h.padStart(2, "0")}:${m.padStart(2, "0")}`;
  const numbers = /^\d+$/;
  if (dom === "*" && month === "*" && minute && numbers.test(minute)) {
    if (hour === "*" && dow === "*" && minute === "0") return { preset: "hourly", time: "09:00", day: 1 };
    if (hour && numbers.test(hour)) {
      if (dow === "*") return { preset: "daily", time: time(hour, minute), day: 1 };
      if (dow === "1-5") return { preset: "weekdays", time: time(hour, minute), day: 1 };
      if (dow && /^[0-6]$/.test(dow)) return { preset: "weekly", time: time(hour, minute), day: Number(dow) };
    }
  }
  return { preset: "custom", time: "09:00", day: 1 };
}

function cronOf(preset: Preset, time: string, day: number, custom: string): string {
  const [h, m] = time.split(":").map((v) => String(Number(v)));
  switch (preset) {
    case "daily":
      return `${m} ${h} * * *`;
    case "weekdays":
      return `${m} ${h} * * 1-5`;
    case "weekly":
      return `${m} ${h} * * ${day}`;
    case "hourly":
      return "0 * * * *";
    default:
      return custom.trim();
  }
}

function ScheduleForm({ id, agents }: { id?: string; agents: AgentInfo[] }) {
  const [form, setForm] = useState<ScheduleInput>({
    name: "",
    agent: agents[0]?.name ?? "",
    model: null,
    task: "",
    cron: "0 9 * * *",
    timezone: BROWSER_ZONE,
    active: true,
  });
  const [preset, setPreset] = useState<Preset>("daily");
  const [time, setTime] = useState("09:00");
  const [day, setDay] = useState(1);
  const [custom, setCustom] = useState("0 9 * * *");
  const [preview, setPreview] = useState<{ when: string; next: string[] } | null>(null);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const zones = useMemo(() => {
    const all = Intl.supportedValuesOf("timeZone");
    return all.includes(form.timezone) ? all : [form.timezone, ...all];
  }, [form.timezone]);

  useEffect(() => {
    if (!id) return;
    client.schedule(id).then(
      (s) => {
        setForm({ name: s.name, agent: s.agent, model: s.model, task: s.task, cron: s.cron, timezone: s.timezone, active: s.status === "active" });
        const p = presetOf(s.cron);
        setPreset(p.preset);
        setTime(p.time);
        setDay(p.day);
        setCustom(s.cron);
      },
      (e) => setError(message(e)),
    );
  }, [id]);
  useEffect(() => {
    if (!form.agent && agents[0]) setForm((f) => ({ ...f, agent: agents[0]!.name }));
  }, [agents, form.agent]);

  const cron = cronOf(preset, time, day, custom);
  useEffect(() => {
    const timer = setTimeout(() => {
      client.previewSchedule(cron, form.timezone).then(
        (p) => {
          setPreview(p);
          setPreviewError(null);
        },
        (e) => {
          setPreview(null);
          setPreviewError(e instanceof HargentApiError ? e.message : String(e));
        },
      );
    }, 300);
    return () => clearTimeout(timer);
  }, [cron, form.timezone]);

  const save = async () => {
    setSaving(true);
    setError(null);
    try {
      const body = { ...form, cron };
      const saved = id ? await client.updateSchedule(id, body) : await client.createSchedule(body);
      go(`/schedules/${saved.id}`);
    } catch (e) {
      setError(message(e));
    } finally {
      setSaving(false);
    }
  };
  const set = (changes: Partial<ScheduleInput>) => setForm((f) => ({ ...f, ...changes }));
  const agent = agents.find((a) => a.name === form.agent);

  return (
    <>
      <PageHeader title={id ? "Edit schedule" : "New schedule"} back={id ? `/schedules/${id}` : "/schedules"} />
      <div className="space-y-4">
        <Field label="Name">
          <input className={input} value={form.name} maxLength={100} onChange={(e) => set({ name: e.target.value })} placeholder="Morning brief" />
        </Field>
        <Field label="Agent">
          <select className={select} value={form.agent} onChange={(e) => set({ agent: e.target.value, model: null })}>
            {agents.map((a) => (
              <option key={a.name} value={a.name}>
                {a.title || a.name}
              </option>
            ))}
          </select>
        </Field>
        {agent && agent.allowed_models.some((m) => m.ref !== agent.model.ref) && (
          <Field label="Model">
            <select className={select} value={form.model ?? ""} onChange={(e) => set({ model: e.target.value || null })}>
              <option value="">Default ({agent.model.title})</option>
              {agent.allowed_models
                .filter((m) => m.ref !== agent.model.ref)
                .map((m) => (
                  <option key={m.ref} value={m.ref}>
                    {m.title}
                  </option>
                ))}
            </select>
          </Field>
        )}
        <Field label="Task" hint="The message sent to the agent at each run.">
          <textarea
            className={`${input} min-h-24`}
            value={form.task}
            onChange={(e) => set({ task: e.target.value })}
            placeholder="Summarize yesterday's open tickets"
          />
        </Field>
        <div className="grid grid-cols-[1fr_auto_auto] items-end gap-2">
          <Field label="When">
            <select className={select} value={preset} onChange={(e) => setPreset(e.target.value as Preset)} aria-label="When">
              <option value="daily">Every day</option>
              <option value="weekdays">Weekdays</option>
              <option value="weekly">Every week</option>
              <option value="hourly">Every hour</option>
              <option value="custom">Custom (cron)</option>
            </select>
          </Field>
          {preset === "weekly" && (
            <select className={select} value={day} onChange={(e) => setDay(Number(e.target.value))} aria-label="Day">
              {DAYS.map((d, i) => (
                <option key={d} value={i}>
                  {d}
                </option>
              ))}
            </select>
          )}
          {(preset === "daily" || preset === "weekdays" || preset === "weekly") && (
            <input type="time" className={input} value={time} onChange={(e) => e.target.value && setTime(e.target.value)} aria-label="Time" />
          )}
        </div>
        {preset === "custom" && (
          <Field label="Cron" hint="Five fields: minute hour day month weekday, e.g. 30 8 * * 1-5.">
            <input className={`${input} font-mono`} value={custom} onChange={(e) => setCustom(e.target.value)} />
          </Field>
        )}
        <Field label="Time zone">
          <select className={select} value={form.timezone} onChange={(e) => set({ timezone: e.target.value })}>
            {zones.map((z) => (
              <option key={z} value={z}>
                {z}
              </option>
            ))}
          </select>
        </Field>
        <div className="rounded-lg bg-zinc-50 px-3 py-2 text-sm" aria-live="polite">
          {previewError ? (
            <span className="text-red-700">{previewError}</span>
          ) : preview ? (
            <>
              <span className="font-medium">{preview.when}</span>
              <span className="text-zinc-500"> · next: {preview.next.map((n) => formatTime(n, form.timezone)).join(", ")}</span>
            </>
          ) : (
            <span className="text-zinc-400">…</span>
          )}
        </div>
        <Toggle label="Active" hint="Paused schedules do not run." checked={form.active} onChange={(active) => set({ active })} />
        <ErrorText error={error} />
        <div className="flex gap-2">
          <button className={primary} disabled={saving || !form.name.trim() || !form.task.trim() || !!previewError} onClick={save}>
            {id ? "Save" : "Create schedule"}
          </button>
          <button className={secondary} onClick={() => go(id ? `/schedules/${id}` : "/schedules")}>
            Cancel
          </button>
        </div>
      </div>
    </>
  );
}
