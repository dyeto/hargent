import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { useAuiState } from "@assistant-ui/react";
import { HargentApiError, type InboxItem, pendingFor, type ThreadState } from "@hargent/react";
import { Bot, Check, ChevronRight, Loader2, Pencil, BookOpenText, Wrench, X } from "lucide-react";
import { createContext, type PropsWithChildren, useContext, useState } from "react";
import { LOAD_TOOLSET, skillRead, toolLabel, ToolsContext, toolsetSummary, useToolLabel } from "../lib/tools";
import { CodeView } from "./CodeView";
import { useThread } from "./threadContext";

type Status = "running" | "approval" | "done" | "error" | "stopped";

const TASK = "task"; // the tool that runs a subagent

function statusOf(state: ThreadState, toolCallId: string): Status {
  if (pendingFor(state, toolCallId)) return "approval";
  if (state.subagents[toolCallId]?.steps.some((c) => pendingFor(state, c.id))) return "approval";
  const tool = state.tools[toolCallId];
  if (tool?.status === "error") return "error";
  if (tool?.status === "done") return "done";
  return state.running ? "running" : "stopped";
}

const GroupOpen = createContext(true);

/** Consecutive tool calls of one answer: one line while collapsed, one line per tool when open. */
export function ToolGroup({ startIndex, endIndex, children }: PropsWithChildren<{ startIndex: number; endIndex: number }>) {
  const { state } = useThread();
  const tools = useContext(ToolsContext);
  const content = useAuiState((s) => s.message.content); // select a stable reference; slice outside
  const parts = content.slice(startIndex, endIndex + 1);
  const calls = parts.flatMap((p) =>
    p.type === "tool-call"
      ? [{ id: p.toolCallId, name: p.toolName, skill: skillRead(p.toolName, p.args), loaded: p.toolName === LOAD_TOOLSET ? toolsetSummary(p.args, p.result) : null }]
      : [],
  );
  const statuses = calls.map((c) => statusOf(state, c.id));
  const [open, setOpen] = useState(false);

  const runningIndex = statuses.findIndex((s) => s === "running");
  const errors = statuses.filter((s) => s === "error").length;
  const subagent = (id: string) => state.subagents[id];
  const title = (c: { id: string; name: string; skill: string | null }) => (c.skill ? `Skill: ${c.skill}` : toolLabel(c.name, tools[c.name]).title);
  const running = runningIndex >= 0 ? calls[runningIndex]! : null;
  const single = calls.length === 1 ? calls[0]! : null;
  let header: string;
  if (running) header = subagent(running.id) ? `${subagent(running.id)!.name} is working…` : `${title(running)}…`;
  else if (statuses.includes("approval")) header = "Waiting for your approval";
  else if (single?.loaded) header = `Load tools · ${single.loaded}`;
  else if (single) header = subagent(single.id) ? `Asked ${subagent(single.id)!.name}` : single.skill ? title(single) : `Used ${title(single)}`;
  else header = `Used ${calls.length} tools`;

  return (
    <div className="my-2 text-sm">
      <button
        className="group flex items-center gap-1.5 rounded-md py-1 text-zinc-500 hover:text-zinc-900"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        {runningIndex >= 0 ? <Loader2 className="size-3.5 animate-spin" /> : single?.skill ? <BookOpenText className="size-3.5" /> : <Wrench className="size-3.5" />}
        <span className={runningIndex >= 0 ? "shimmer" : ""}>{header}</span>
        {errors > 0 && <span className="text-red-600">· {errors} failed</span>}
        <ChevronRight className={`size-3.5 transition ${open ? "rotate-90" : ""}`} />
      </button>
      <GroupOpen.Provider value={open}>
        <div className={open ? "mt-1 ml-1.5 border-l border-zinc-200 pl-3" : ""}>{children}</div>
      </GroupOpen.Provider>
    </div>
  );
}

/** One tool call of an answer; a `task` call shows the subagent it ran. */
export const ToolLine: ToolCallMessagePartComponent = ({ toolCallId, toolName, args, result, isError }) => {
  const { state } = useThread();
  const groupOpen = useContext(GroupOpen);
  if (toolName === TASK && state.subagents[toolCallId]) {
    return <SubagentLine toolCallId={toolCallId} result={result} isError={isError} visible={groupOpen} />;
  }
  return <ToolRow toolCallId={toolCallId} toolName={toolName} args={args} result={result} isError={isError} visible={groupOpen} />;
};

type RowProps = { toolCallId: string; toolName: string; args: unknown; result?: unknown; isError?: boolean; visible: boolean };

/** A subagent's work: its name and task, its own tool calls when open, and its answer. A pending
 * approval inside it stays visible when closed. */
function SubagentLine({ toolCallId, result, isError, visible }: { toolCallId: string; result?: unknown; isError?: boolean; visible: boolean }) {
  const { state } = useThread();
  const run = state.subagents[toolCallId]!;
  const status = statusOf(state, toolCallId);
  const [open, setOpen] = useState(false);
  const waiting = run.steps.some((c) => pendingFor(state, c.id));
  if (!visible && !waiting) return null;
  const tool = (id: string) => state.tools[id];

  return (
    <div className="my-1">
      <button
        className="flex w-full items-center gap-2 rounded-md px-1 py-1 text-left hover:bg-zinc-50"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        <Bot className="size-3.5 shrink-0 text-zinc-400" />
        <span className="shrink-0 rounded bg-zinc-100 px-1.5 text-xs text-zinc-600">{run.name}</span>
        <span className="truncate text-zinc-800">{run.description}</span>
        <span className="ml-auto shrink-0">
          <StatusMark status={status} />
        </span>
      </button>
      {(open || waiting) && (
        <div className="mt-1 ml-1.5 border-l border-zinc-200 pl-3">
          {run.steps.map((c) => (
            <ToolRow
              key={c.id}
              toolCallId={c.id}
              toolName={c.name}
              args={c.args}
              result={tool(c.id)?.result}
              isError={tool(c.id)?.status === "error"}
              visible={open}
            />
          ))}
          {open && run.steps.length === 0 && status === "running" && <p className="py-1 text-xs text-zinc-400">Starting…</p>}
          {open && result !== undefined && (
            <div className="mt-1 mb-2 rounded-lg bg-zinc-50 p-2 text-xs">
              <div className="mb-1 font-medium text-zinc-500">{isError ? "Error" : "Answer"}</div>
              <CodeView value={result} error={isError} className="max-h-60" />
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** One tool call: fixed icon, readable name, status on the right; click for arguments and result.
 * A pending approval stays visible when its group is collapsed. */
function ToolRow({ toolCallId, toolName, args, result, isError, visible }: RowProps) {
  const { state } = useThread();
  const toolTitle = useToolLabel(toolName);
  const skill = skillRead(toolName, args);
  const label = skill
    ? { title: `Skill: ${skill}`, server: null }
    : toolName === LOAD_TOOLSET
      ? { ...toolTitle, server: toolsetSummary(args, result) }
      : toolTitle;
  const item = pendingFor(state, toolCallId);
  const status = statusOf(state, toolCallId);
  const [open, setOpen] = useState(false);
  if (!visible && !item) return null;

  return (
    <div className="my-1">
      <button
        className="flex w-full items-center gap-2 rounded-md px-1 py-1 text-left hover:bg-zinc-50"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        {skill ? <BookOpenText className="size-3.5 shrink-0 text-zinc-400" /> : <Wrench className="size-3.5 shrink-0 text-zinc-400" />}
        <span className="truncate text-zinc-800">{label.title}</span>
        {label.server && <span className="shrink-0 rounded bg-zinc-100 px-1.5 text-xs text-zinc-500">{label.server}</span>}
        <span className="ml-auto shrink-0">
          <StatusMark status={status} />
        </span>
      </button>
      {open && (
        <div className="mt-1 mb-2 space-y-2 rounded-lg bg-zinc-50 p-2 text-xs">
          <div>
            <div className="mb-1 font-medium text-zinc-500">Arguments</div>
            <CodeView value={args} />
          </div>
          {result !== undefined && (
            <div>
              <div className="mb-1 font-medium text-zinc-500">{isError ? "Error" : "Result"}</div>
              <CodeView value={result} error={isError} className="max-h-60" />
            </div>
          )}
        </div>
      )}
      {item && (
        <Approval itemId={item.item_id} args={args} allowed={item.allowed_decisions} title={label.title} summary={summaryOf(item)} />
      )}
    </div>
  );
}

/** Approvals whose tool call is not shown in the conversation (e.g. inside a subagent, after a reload). */
export function LooseApprovals() {
  const { state } = useThread();
  const shown = new Set<string>();
  for (const id of state.order) for (const c of state.messages[id]?.toolCalls ?? []) shown.add(c.id);
  for (const run of Object.values(state.subagents)) for (const c of run.steps) shown.add(c.id);
  const loose = Object.values(state.inbox).filter(
    (i) => i.kind === "tool_approval" && !(i.tool_call_id && shown.has(i.tool_call_id)),
  );
  return (
    <>
      {loose.map((i) => (
        <LooseApproval
          key={i.item_id}
          name={i.action?.name ?? ""}
          itemId={i.item_id}
          args={i.action?.args ?? {}}
          allowed={i.allowed_decisions}
          summary={summaryOf(i)}
        />
      ))}
    </>
  );
}

function LooseApproval(props: { name: string; itemId: string; args: unknown; allowed: string[]; summary: string | null }) {
  const label = useToolLabel(props.name);
  return <Approval itemId={props.itemId} args={props.args} allowed={props.allowed} title={label.title} summary={props.summary} />;
}

/** What the tool says it will do, in words (the schedule tools), when it says more than its name. */
function summaryOf(item: InboxItem): string | null {
  const name = item.action?.name ?? "";
  const meta = item.metadata ?? {};
  const server = typeof meta.server === "string" ? meta.server : "";
  const generic = [name, `Run ${name}?`, server ? `${server}: ${String(meta.tool ?? "")}` : ""];
  return item.message && !generic.includes(item.message) ? item.message : null;
}

function StatusMark({ status }: { status: Status }) {
  if (status === "running") return <Loader2 className="size-3.5 animate-spin text-zinc-400" aria-label="Running" />;
  if (status === "done") return <Check className="size-3.5 text-emerald-600" aria-label="Done" />;
  if (status === "error") return <X className="size-3.5 text-red-600" aria-label="Failed" />;
  if (status === "approval") return <span className="text-xs text-amber-700">Needs approval</span>;
  return <span className="text-xs text-zinc-400">Not run</span>;
}

function Approval(props: { itemId: string; args: unknown; allowed: string[]; title: string; summary?: string | null }) {
  const { answer } = useThread();
  const [mode, setMode] = useState<"buttons" | "edit" | "respond">("buttons");
  const [draft, setDraft] = useState(JSON.stringify(props.args, null, 2));
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (value: Parameters<typeof answer>[1]) => {
    setBusy(true);
    setError(null);
    try {
      await answer(props.itemId, value);
    } catch (err) {
      setError(err instanceof HargentApiError ? err.message : String(err));
      setBusy(false);
    }
  };
  const submitEdit = () => {
    try {
      void run({ type: "edit", args: JSON.parse(draft) });
    } catch {
      setError("Arguments must be valid JSON");
    }
  };
  const can = (d: string) => props.allowed.includes(d);
  const btn = "rounded-lg px-3 py-1.5 text-xs font-medium disabled:opacity-50";

  return (
    <div className="my-2 rounded-xl border border-amber-200 bg-amber-50 p-3">
      <p className="mb-2 text-xs text-amber-900">
        Allow <strong>{props.title}</strong> to run?
      </p>
      {mode === "buttons" &&
        (props.summary ? (
          <p className="mb-2 rounded-lg bg-white/70 p-2 text-sm text-zinc-800">{props.summary}</p>
        ) : (
          <CodeView value={props.args} className="mb-2 max-h-40 rounded-lg bg-white/70 p-2 text-xs" />
        ))}
      {mode === "edit" && (
        <textarea
          className="mb-2 h-28 w-full rounded-lg border border-zinc-300 bg-white p-2 font-mono text-xs"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          aria-label="Tool arguments"
        />
      )}
      {mode === "respond" && (
        <input
          className="mb-2 w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-xs"
          placeholder="Tell the agent what to do instead"
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-label="Response to the agent"
        />
      )}
      <div className="flex flex-wrap gap-2">
        {mode === "buttons" && (
          <>
            {can("approve") && (
              <button disabled={busy} className={`${btn} bg-zinc-900 text-white`} onClick={() => run({ type: "approve" })}>
                Approve
              </button>
            )}
            {can("approve") && (
              <button
                disabled={busy}
                className={`${btn} border border-zinc-300 bg-white`}
                onClick={() => run({ type: "approve", allow_thread: true })}
              >
                Always allow in this chat
              </button>
            )}
            {can("edit") && (
              <button disabled={busy} className={`${btn} border border-zinc-300 bg-white`} onClick={() => setMode("edit")}>
                <Pencil className="mr-1 inline size-3" />
                Edit
              </button>
            )}
            {can("respond") && (
              <button disabled={busy} className={`${btn} border border-zinc-300 bg-white`} onClick={() => setMode("respond")}>
                Respond
              </button>
            )}
            {can("reject") && (
              <button disabled={busy} className={`${btn} text-red-700`} onClick={() => run({ type: "reject" })}>
                Reject
              </button>
            )}
          </>
        )}
        {mode === "edit" && (
          <button disabled={busy} className={`${btn} bg-zinc-900 text-white`} onClick={submitEdit}>
            Run with these arguments
          </button>
        )}
        {mode === "respond" && (
          <button
            disabled={busy || !text.trim()}
            className={`${btn} bg-zinc-900 text-white`}
            onClick={() => run({ type: "respond", message: text })}
          >
            Send
          </button>
        )}
        {mode !== "buttons" && (
          <button className={btn} onClick={() => setMode("buttons")}>
            Back
          </button>
        )}
      </div>
      {error && <p className="mt-2 text-xs text-red-700">{error}</p>}
    </div>
  );
}
