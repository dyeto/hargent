import {
  ActionBarPrimitive,
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAui,
  useAuiState,
} from "@assistant-ui/react";
import {
  type AgentInfo,
  HargentApiError,
  type SkillInfo,
  type Thread,
  type ToolInfo,
  type TurnInfo,
  type TurnUsage,
  useHargentRuntime,
  useHargentThread,
} from "@hargent/react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  Copy,
  Gauge,
  MessageCircleQuestion,
  Pencil,
  RefreshCw,
  BookOpenText,
  Square,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import { createContext, type ReactNode, useContext, useEffect, useRef, useState } from "react";
import { client } from "../client";
import { confirmAction } from "../lib/confirm";
import { formatCost, formatCount } from "../lib/format";
import { focusMessageBox, useShortcuts } from "../lib/shortcuts";
import { ToolsContext } from "../lib/tools";
import { ConnectCard } from "./Connect";
import { MarkdownText } from "./Markdown";
import { modelOptions, Picker } from "./Picker";
import { ReasoningGroup, ReasoningText } from "./Reasoning";
import { ThreadContext, useThread } from "./threadContext";
import { LooseApprovals, ToolGroup, ToolLine } from "./ToolGroup";
import { Todos } from "./Todos";

/** A shared chat: messages without edit, feedback or regenerate. */
export const ReadOnlyContext = createContext(false);

type Props = {
  threadId: string | null;
  agents: AgentInfo[];
  /** The agent list arrived (until then nothing can be sent). */
  agentsLoaded: boolean;
  agent: string;
  onAgentChange: (name: string) => void;
  onCreated: (id: string) => void;
  /** Title or status of the open thread changed (pushed by its event stream). */
  onThreadChange: (thread: Thread) => void;
  /** Text put in the message box of a new chat, not sent. */
  draft?: string | null;
};

export function ThreadView({ threadId, agents, agentsLoaded, agent, onAgentChange, onCreated, onThreadChange, draft }: Props) {
  const thread = useHargentThread(client, threadId);
  const current = thread.state.thread;
  const agentName = current?.agent_id ?? agent;
  const [sendError, setSendError] = useState<string | null>(null);
  const [tools, setTools] = useState<Record<string, ToolInfo>>({});
  const [newModel, setNewModel] = useState<string | null>(null); // model picked before the first message
  const [skills, setSkills] = useState<SkillInfo[]>([]); // the agent's skills users can choose with /
  const [chosen, setChosen] = useState<string[]>([]); // chosen for the next message
  const chosenRef = useRef(chosen);
  chosenRef.current = chosen;
  const agentInfo = agents.find((a) => a.name === agentName);
  // A chat whose agent the user can no longer use (access removed, agent disabled or deleted) stays readable.
  const agentGone = agentsLoaded && !!current && !agentInfo;

  useEffect(() => {
    if (current) onThreadChange(current);
  }, [current?.id, current?.title, current?.status]);

  useEffect(() => {
    if (!agentName) return;
    let stale = false;
    void client
      .agentTools(agentName)
      .then((list) => !stale && setTools(Object.fromEntries(list.map((t) => [t.name, t]))))
      .catch(() => !stale && setTools({}));
    setChosen([]);
    void client
      .agentSkills(agentName)
      .then((list) => !stale && setSkills(list))
      .catch(() => !stale && setSkills([]));
    return () => {
      stale = true;
    };
  }, [agentName]);
  const inUse = new Set(Object.values(thread.state.messages).flatMap((m) => (m.skill ? [m.skill.name] : [])));
  const skillMenu: SkillMenuProps = {
    skills,
    chosen,
    inUse,
    onChoose: (name) => setChosen((list) => (list.includes(name) ? list : [...list, name])),
    onRemove: (name) => setChosen((list) => list.filter((n) => n !== name)),
  };

  // A question from the agent is answered from the message box.
  const question = Object.values(thread.state.inbox).find((i) => i.kind === "question");
  const connect = Object.values(thread.state.inbox).find((i) => i.kind === "mcp_auth");
  const runtime = useHargentRuntime(thread.state, {
    onSend: async (text) => {
      setSendError(null);
      try {
        if (threadId && question) await thread.answer(question.item_id, { type: "respond", value: text });
        else if (threadId) {
          await thread.send(text, chosenRef.current);
          setChosen([]);
        } else {
          const created = await client.createThread(agent, text, newModel, chosenRef.current);
          setChosen([]);
          onCreated(created.thread.id);
        }
      } catch (err) {
        setSendError(err instanceof HargentApiError ? err.message : String(err));
      }
    },
    onCancel: thread.cancel,
    onRegenerate: thread.regenerate,
  });
  const interrupted = Object.keys(thread.state.inbox).length > 0;
  useShortcuts({ stop: thread.state.running ? () => void thread.cancel() : undefined });
  const last = thread.state.order.at(-1);
  const lastMessage = last ? thread.state.messages[last] : undefined;
  const waiting =
    thread.state.running &&
    (!lastMessage ||
      lastMessage.role === "user" ||
      (!lastMessage.text && !lastMessage.reasoning && !lastMessage.toolCalls.length));

  return (
    <ThreadContext.Provider value={thread}>
      <ToolsContext.Provider value={tools}>
        <AssistantRuntimeProvider runtime={runtime}>
          <ThreadPrimitive.Root className="flex h-full flex-col">
            {threadId === null ? (
              <Welcome
                agentInfo={agentInfo}
                agentsLoaded={agentsLoaded}
                sendError={sendError}
                skillMenu={skillMenu}
                draft={draft}
                pickers={
                  <>
                    {agents.length > 1 && (
                      <Picker
                        label="Agent"
                        value={agent}
                        options={agents.map((a) => ({ value: a.name, label: a.title, description: a.description }))}
                        onChange={(name) => {
                          setNewModel(null);
                          onAgentChange(name);
                        }}
                      />
                    )}
                    {agentInfo && agentInfo.allowed_models.length > 0 && (
                      <Picker
                        label="Model"
                        value={newModel ?? agentInfo.model.ref}
                        options={modelOptions(agentInfo.model, agentInfo.allowed_models)}
                        onChange={setNewModel}
                      />
                    )}
                  </>
                }
              />
            ) : (
              <>
                <ThreadPrimitive.Viewport className="relative flex-1 overflow-y-auto">
                  <div className="mx-auto w-full max-w-3xl px-4 pt-12 pb-6">
                    <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
                    <LooseApprovals />
                    {question && (
                      <Question
                        text={question.message ?? JSON.stringify(question.value, null, 2)}
                        options={question.options ?? []}
                        onPick={(value) =>
                          thread
                            .answer(question.item_id, { type: "respond", value })
                            .catch((err) => setSendError(err instanceof HargentApiError ? err.message : String(err)))
                        }
                      />
                    )}
                    {connect && (
                      <ConnectCard
                        key={connect.item_id}
                        server={connect.server ?? ""}
                        title={connect.title ?? connect.server ?? ""}
                        authType={connect.auth_type ?? "oauth"}
                        helpUrl={connect.help_url}
                        onAnswer={(value) =>
                          thread
                            .answer(connect.item_id, { type: "respond", value })
                            .catch((err) => setSendError(err instanceof HargentApiError ? err.message : String(err)))
                        }
                      />
                    )}
                    {waiting && <Working />}
                    {thread.state.error && !thread.state.running && (
                      <div className="my-3 flex items-center justify-between gap-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">
                        <span>{thread.state.error}</span>
                        <button
                          className="flex shrink-0 items-center gap-1 rounded-md border border-red-200 bg-white px-2 py-1 text-xs hover:bg-red-100"
                          onClick={() => void thread.regenerate()}
                        >
                          <RefreshCw className="size-3" /> Retry
                        </button>
                      </div>
                    )}
                  </div>
                  <ThreadPrimitive.ScrollToBottom
                    aria-label="Scroll to the latest message"
                    className="sticky bottom-3 mx-auto flex size-8 items-center justify-center rounded-full border border-zinc-200 bg-white shadow-sm disabled:invisible"
                  >
                    <ArrowDown className="size-4" />
                  </ThreadPrimitive.ScrollToBottom>
                </ThreadPrimitive.Viewport>
                <div className="mx-auto w-full max-w-3xl px-4 pb-4">
                  {thread.connection === "reconnecting" && (
                    <p className="mb-2 rounded-lg bg-zinc-100 px-3 py-1.5 text-xs text-zinc-600">Reconnecting…</p>
                  )}
                  {current && agentInfo && current.agent_version < agentInfo.version && !thread.state.running && !interrupted && (
                    <div className="mb-2 flex items-center justify-between rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-700">
                      <span>This agent has a newer version.</span>
                      <button
                        className="underline"
                        onClick={() =>
                          client
                            .upgradeThread(current.id)
                            .catch((err) => setSendError(err instanceof HargentApiError ? err.message : String(err)))
                        }
                      >
                        Use latest version
                      </button>
                    </div>
                  )}
                  {interrupted && (
                    <div className="mb-2 flex items-center justify-between rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
                      <span>
                        {question ? "Type your answer below." : "The agent is waiting for your decision above."}
                      </span>
                      <button className="underline" onClick={() => void thread.cancelInbox()}>
                        Dismiss and continue
                      </button>
                    </div>
                  )}
                  {agentGone && (
                    <p className="mb-2 rounded-lg bg-zinc-100 px-3 py-2 text-xs text-zinc-700">
                      This chat's agent is no longer available to you. You can read the chat but not continue it.
                    </p>
                  )}
                  {sendError && <p className="mb-2 text-xs text-red-700">{sendError}</p>}
                  <Composer
                    skillMenu={question ? undefined : skillMenu}
                    disabled={agentGone || (interrupted && !question)}
                    placeholder={agentGone ? "Agent not available" : question ? "Your answer" : undefined}
                    pickers={
                      current &&
                      agentInfo &&
                      agentInfo.allowed_models.length > 0 && (
                        <Picker
                          label="Model"
                          value={current.model_override ?? agentInfo.model.ref}
                          options={modelOptions(agentInfo.model, agentInfo.allowed_models)}
                          onChange={(model) => {
                            setSendError(null);
                            client
                              .setThreadModel(current.id, model === agentInfo.model.ref ? null : model)
                              .catch((err) => setSendError(err instanceof HargentApiError ? err.message : String(err)));
                          }}
                        />
                      )
                    }
                  />
                </div>
              </>
            )}
          </ThreadPrimitive.Root>
        </AssistantRuntimeProvider>
      </ToolsContext.Provider>
    </ThreadContext.Provider>
  );
}

function Welcome(props: {
  agentInfo: AgentInfo | undefined;
  agentsLoaded: boolean;
  sendError: string | null;
  pickers: ReactNode;
  skillMenu: SkillMenuProps;
  draft?: string | null;
}) {
  const aui = useAui();
  useEffect(() => {
    if (!props.draft) return;
    aui.composer.setText(props.draft);
    focusMessageBox();
  }, [props.draft]);
  return (
    <div className="flex flex-1 flex-col items-center justify-center overflow-y-auto px-4">
      <div className="w-full max-w-3xl">
        <h2 className="mb-6 text-center text-2xl font-semibold">What can I help with?</h2>
        {props.sendError && <p className="mb-2 text-xs text-red-700">{props.sendError}</p>}
        <Composer
          disabled={!props.agentInfo}
          placeholder={props.agentInfo ? undefined : props.agentsLoaded ? "No agent is available to you" : "Loading…"}
          pickers={props.pickers}
          skillMenu={props.skillMenu}
        />
        {props.agentInfo && props.agentInfo.starters.length > 0 && <Starters starters={props.agentInfo.starters} />}
      </div>
    </div>
  );
}

function Starters({ starters }: { starters: string[] }) {
  return (
    <div className="mt-3 flex flex-wrap justify-center gap-2">
      {starters.map((s) => (
        <ThreadPrimitive.Suggestion
          key={s}
          prompt={s}
          send
          className="rounded-full border border-zinc-200 px-3 py-1.5 text-sm text-zinc-600 hover:bg-zinc-50"
        >
          {s}
        </ThreadPrimitive.Suggestion>
      ))}
    </div>
  );
}

function Working() {
  return (
    <div className="my-4 flex items-center gap-1" role="status" aria-label="The agent is working">
      {[0, 1, 2].map((i) => (
        <span
          key={i}
          className="size-1.5 animate-bounce rounded-full bg-zinc-400"
          style={{ animationDelay: `${i * 120}ms` }}
        />
      ))}
    </div>
  );
}

function Question({ text, options, onPick }: { text: string; options: string[]; onPick: (value: string) => void }) {
  return (
    <div className="my-3 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3 text-sm text-amber-950">
      <p className="mb-1 flex items-center gap-1.5 text-xs font-medium text-amber-800">
        <MessageCircleQuestion className="size-3.5" /> Question
      </p>
      <p className="whitespace-pre-wrap">{text}</p>
      {options.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-2">
          {options.map((option) => (
            <button
              key={option}
              className="rounded-full border border-amber-300 bg-white px-3 py-1 text-sm hover:bg-amber-100"
              onClick={() => onPick(option)}
            >
              {option}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

type SkillMenuProps = {
  skills: SkillInfo[];
  chosen: string[];
  /** Skills already added to the chat. */
  inUse: Set<string>;
  onChoose: (name: string) => void;
  onRemove: (name: string) => void;
};

/** Typing `/` lists the agent's skills; typing filters, Enter or a click chooses. Chosen skills show as
 * chips until the message is sent. */
function useSkillMenu(menu: SkillMenuProps | undefined) {
  const aui = useAui();
  const text = useAuiState((s) => s.composer.text);
  const [active, setActive] = useState(0);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const query = /^\/([a-z0-9-]*)$/.exec(text)?.[1];
  const options =
    menu && query !== undefined && dismissed !== text
      ? menu.skills.filter((s) => !menu.chosen.includes(s.name) && (s.name.includes(query) || s.description.toLowerCase().includes(query)))
      : [];
  useEffect(() => setActive(0), [query]);
  const choose = (skill: SkillInfo) => {
    menu?.onChoose(skill.name);
    aui.composer.setText("");
  };
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (options.length === 0) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => (i + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
    } else if ((e.key === "Enter" && !e.shiftKey) || e.key === "Tab") {
      e.preventDefault();
      choose(options[Math.min(active, options.length - 1)]!);
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      setDismissed(text);
    }
  };
  return { options, active, setActive, choose, onKeyDown };
}

function Composer({
  disabled,
  placeholder,
  pickers,
  skillMenu,
}: {
  disabled: boolean;
  placeholder?: string;
  pickers?: ReactNode;
  skillMenu?: SkillMenuProps;
}) {
  const menu = useSkillMenu(skillMenu);
  return (
    <ComposerPrimitive.Root className="relative flex flex-col rounded-3xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-zinc-500">
      {menu.options.length > 0 && (
        <div
          role="listbox"
          aria-label="Skills"
          className="absolute inset-x-0 bottom-full z-30 mb-2 max-h-72 overflow-y-auto rounded-2xl border border-zinc-200 bg-white p-1 shadow-lg"
        >
          {menu.options.map((s, i) => (
            <button
              key={s.name}
              type="button"
              role="option"
              aria-selected={i === menu.active}
              className={`flex w-full items-center gap-2.5 rounded-xl px-3 py-1.5 text-left text-sm ${i === menu.active ? "bg-zinc-100" : ""}`}
              onMouseEnter={() => menu.setActive(i)}
              onMouseDown={(e) => e.preventDefault()} // keep the focus in the message box
              onClick={() => menu.choose(s)}
            >
              <BookOpenText className="size-4 shrink-0 text-zinc-400" />
              <span className="shrink-0 font-medium">{s.name}</span>
              <span className="min-w-0 flex-1 truncate text-zinc-500" title={s.description}>
                {s.description}
              </span>
              {skillMenu?.inUse.has(s.name) && <span className="shrink-0 rounded bg-zinc-100 px-1.5 text-xs text-zinc-500">in use</span>}
            </button>
          ))}
        </div>
      )}
      {skillMenu && skillMenu.chosen.length > 0 && (
        <div className="flex flex-wrap gap-1.5 px-2 pt-1">
          {skillMenu.chosen.map((name) => (
            <span key={name} className="flex items-center gap-1 rounded-full bg-zinc-100 py-0.5 pr-1 pl-2 text-xs text-zinc-700">
              <BookOpenText className="size-3" /> {name}
              <button className="rounded-full p-0.5 hover:bg-zinc-200" aria-label={`Remove skill ${name}`} onClick={() => skillMenu.onRemove(name)}>
                <X className="size-3" />
              </button>
            </span>
          ))}
        </div>
      )}
      <ComposerPrimitive.Input
        autoFocus
        disabled={disabled}
        placeholder={placeholder ?? (disabled ? "Answer the pending approval first" : "Ask anything")}
        aria-label="Message"
        onKeyDown={menu.onKeyDown}
        className="max-h-48 resize-none bg-transparent px-3 py-1.5 text-sm outline-none"
      />
      <div className="flex items-center justify-end gap-1">
        {pickers}
        <ThreadPrimitive.If running={false}>
          <ComposerPrimitive.Send
            disabled={disabled}
            aria-label="Send"
            className="grid size-8 place-items-center rounded-full bg-zinc-900 text-white disabled:opacity-30"
          >
            <ArrowUp className="size-4" />
          </ComposerPrimitive.Send>
        </ThreadPrimitive.If>
        <ThreadPrimitive.If running>
          <ComposerPrimitive.Cancel
            aria-label="Stop"
            title="Stop (Esc)"
            className="grid size-8 place-items-center rounded-full bg-zinc-900 text-white"
          >
            <Square className="size-3 fill-current" />
          </ComposerPrimitive.Cancel>
        </ThreadPrimitive.If>
      </div>
    </ComposerPrimitive.Root>
  );
}

/** A user message with copy and edit. Editing restarts the conversation from it (later messages are
 * removed, after a confirmation for an older message); not during a run or with pending approvals. */
export function UserMessage() {
  const readOnly = useContext(ReadOnlyContext);
  const thread = useThread();
  const { state } = thread;
  const id = useAuiState((s) => s.message.id);
  const text = useAuiState((s) => {
    const part = s.message.content[0];
    return part?.type === "text" ? part.text : "";
  });
  const [draft, setDraft] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const skills = useAuiState((s) => (s.message.metadata?.custom as { skills?: SkillInfo[] } | undefined)?.skills);
  const locked = state.running || Object.keys(state.inbox).length > 0;
  const btn = "rounded-md p-1.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-900 disabled:opacity-40 disabled:hover:bg-transparent";

  const save = async () => {
    if (draft === null || !draft.trim()) return;
    const lastUser = [...state.order].reverse().find((m) => state.messages[m]?.role === "user" && !state.messages[m]?.skill);
    if (
      id !== lastUser &&
      !(await confirmAction({ title: "Edit this message?", message: "The messages after it will be removed.", action: "Edit" }))
    )
      return;
    setBusy(true);
    setError(null);
    try {
      await thread.edit(id, draft.trim());
      setDraft(null);
    } catch (err) {
      setError(err instanceof HargentApiError ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  if (draft !== null)
    return (
      <MessagePrimitive.Root className="my-4 flex justify-end">
        <div className="w-full max-w-[80%] rounded-3xl bg-zinc-100 p-3">
          <textarea
            className="max-h-60 min-h-16 w-full resize-y bg-transparent px-1 text-sm outline-none"
            value={draft}
            autoFocus
            aria-label="Edit message"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") setDraft(null);
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                void save();
              }
            }}
          />
          {error && <p className="px-1 text-xs text-red-700">{error}</p>}
          <div className="mt-1 flex justify-end gap-2">
            <button className="rounded-full px-3 py-1.5 text-xs hover:bg-zinc-200" onClick={() => setDraft(null)}>
              Cancel
            </button>
            <button
              className="rounded-full bg-zinc-900 px-3 py-1.5 text-xs text-white disabled:opacity-50"
              aria-label="Send edited message"
              disabled={busy || locked || !draft.trim()}
              onClick={() => void save()}
            >
              Send
            </button>
          </div>
        </div>
      </MessagePrimitive.Root>
    );
  return (
    <MessagePrimitive.Root className="group my-4 flex flex-col items-end">
      {skills && skills.length > 0 && (
        <div className="mb-1.5 flex max-w-[80%] flex-wrap justify-end gap-1.5">
          {skills.map((s) => (
            <span key={s.name} title={s.description} className="flex items-center gap-1 rounded-full border border-zinc-200 px-2 py-0.5 text-xs text-zinc-500">
              <BookOpenText className="size-3" /> {s.name}
            </span>
          ))}
        </div>
      )}
      <div className="max-w-[80%] rounded-3xl bg-zinc-100 px-4 py-2 text-sm whitespace-pre-wrap">
        <MessagePrimitive.Parts />
      </div>
      {/* Shown on hover or keyboard focus; always on touch screens. */}
      <ActionBarPrimitive.Root
        autohide="never"
        className="mt-1 flex gap-0.5 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100 pointer-coarse:opacity-100"
      >
        <ActionBarPrimitive.Copy className={btn} aria-label="Copy message">
          <MessagePrimitive.If copied>
            <Check className="size-4" />
          </MessagePrimitive.If>
          <MessagePrimitive.If copied={false}>
            <Copy className="size-4" />
          </MessagePrimitive.If>
        </ActionBarPrimitive.Copy>
        {state.thread && !readOnly && (
          <button
            className={btn}
            aria-label="Edit message"
            title={locked ? "Wait for the agent to finish" : "Edit"}
            disabled={locked}
            onClick={() => setDraft(text)}
          >
            <Pencil className="size-4" />
          </button>
        )}
      </ActionBarPrimitive.Root>
    </MessagePrimitive.Root>
  );
}

export function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="group my-4 text-sm leading-relaxed">
      <TurnTodos />
      <MessagePrimitive.Parts
        components={{
          Text: MarkdownText,
          Reasoning: ReasoningText,
          ReasoningGroup,
          ToolGroup,
          tools: { Fallback: ToolLine },
        }}
      />
      <MessageActions />
    </MessagePrimitive.Root>
  );
}

/** The plan this answer wrote, at its top: live while the answer runs, kept after. */
function TurnTodos() {
  const todos = useAuiState((s) => (s.message.metadata?.custom as TurnInfo | undefined)?.todos);
  const running = useAuiState((s) => s.message.status?.type === "running");
  return todos ? <Todos todos={todos} running={running} /> : null;
}

function MessageActions() {
  const readOnly = useContext(ReadOnlyContext);
  const { state, rate } = useThread();
  const last = useAuiState((s) => s.message.isLast);
  const writing = useAuiState((s) => s.message.status?.type === "running");
  const info = useAuiState((s) => s.message.metadata?.custom as TurnInfo | undefined);
  const rating = info ? state.feedback[info.messageId] : undefined;
  // Always visible, except on the answer still being written or waiting for an approval.
  if (writing || (last && Object.keys(state.inbox).length > 0)) return null;
  const btn = "rounded-md p-1.5 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-900";
  return (
    <ActionBarPrimitive.Root autohide="never" className="mt-1 flex gap-0.5">
      <ActionBarPrimitive.Copy className={btn} aria-label="Copy">
        <MessagePrimitive.If copied>
          <Check className="size-4" />
        </MessagePrimitive.If>
        <MessagePrimitive.If copied={false}>
          <Copy className="size-4" />
        </MessagePrimitive.If>
      </ActionBarPrimitive.Copy>
      {info && !readOnly && (
        <>
          <button
            className={`${btn} ${rating === "up" ? "text-zinc-900" : ""}`}
            aria-label="Good response"
            aria-pressed={rating === "up"}
            onClick={() => void rate(info.messageId, rating === "up" ? null : "up")}
          >
            <ThumbsUp className={`size-4 ${rating === "up" ? "fill-current" : ""}`} />
          </button>
          <button
            className={`${btn} ${rating === "down" ? "text-zinc-900" : ""}`}
            aria-label="Bad response"
            aria-pressed={rating === "down"}
            onClick={() => void rate(info.messageId, rating === "down" ? null : "down")}
          >
            <ThumbsDown className={`size-4 ${rating === "down" ? "fill-current" : ""}`} />
          </button>
        </>
      )}
      {!readOnly && (
        <MessagePrimitive.If last>
          <ActionBarPrimitive.Reload className={btn} aria-label="Regenerate">
            <RefreshCw className="size-4" />
          </ActionBarPrimitive.Reload>
        </MessagePrimitive.If>
      )}
      {info?.usage && <UsageInfo usage={info.usage} className={btn} />}
    </ActionBarPrimitive.Root>
  );
}

/** Token counts and cost of an answer, on hover or focus. */
function UsageInfo({ usage, className }: { usage: TurnUsage; className: string }) {
  const lines: string[] = [];
  if (usage.input_tokens !== undefined || usage.output_tokens !== undefined) {
    lines.push(`${formatCount(usage.input_tokens ?? 0)} tokens in · ${formatCount(usage.output_tokens ?? 0)} out`);
    const extra = [
      usage.cache_read_tokens ? `${formatCount(usage.cache_read_tokens)} cached` : "",
      usage.reasoning_tokens ? `${formatCount(usage.reasoning_tokens)} reasoning` : "",
    ].filter(Boolean);
    if (extra.length) lines.push(extra.join(" · "));
  }
  if (usage.cost !== undefined) lines.push(usage.cost === null ? "Cost unknown (no price)" : formatCost(usage.cost));
  if (usage.models.length > 1) lines.push(usage.models.join(", "));
  if (!lines.length) return null;
  return (
    <span className="group relative inline-flex">
      <button className={className} aria-label={`Usage: ${lines.join("; ")}`}>
        <Gauge className="size-4" />
      </button>
      <span
        role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 z-20 mb-1 hidden -translate-x-1/2 rounded-md bg-zinc-900 px-2 py-1 text-xs whitespace-nowrap text-white group-focus-within:block group-hover:block"
      >
        {lines.map((line) => (
          <span key={line} className="block">
            {line}
          </span>
        ))}
      </span>
    </span>
  );
}
