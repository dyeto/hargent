import type { AgentInfo, Me, Thread, UserEvent } from "@hargent/react";
import { PanelLeft, Share, SquarePen } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { client } from "../client";
import { go, usePath, useThreadRoute } from "../lib/router";
import { focusMessageBox, HINTS, useShortcuts } from "../lib/shortcuts";
import { Schedules } from "./Schedules";
import { ShareDialog } from "./Share";
import { Sidebar } from "./Sidebar";
import { ThreadView } from "./ThreadView";

const isNarrow = () => window.matchMedia("(max-width: 767px)").matches;

export function Chat({ onSignOut }: { onSignOut: () => void }) {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [agentsLoaded, setAgentsLoaded] = useState(false);
  const [agent, setAgent] = useState<string>("");
  const [threads, setThreads] = useState<Thread[]>([]);
  const [showArchived, setShowArchived] = useState(false);
  const [current, navigate] = useThreadRoute();
  const [me, setMe] = useState<Me | null>(null);
  const [pending, setPending] = useState<string[]>([]);
  const [sidebar, setSidebar] = useState(() => !isNarrow());
  const [sharing, setSharing] = useState<string | null>(null); // thread whose Share dialog is open
  const [schedulesEnabled, setSchedulesEnabled] = useState(false);
  const [draft, setDraft] = useState<string | null>(null); // message box text of the next new chat
  const path = usePath();
  const onSchedules = schedulesEnabled && (path === "/schedules" || path.startsWith("/schedules/"));

  const reload = useCallback(async () => setThreads(await client.threads(showArchived)), [showArchived]);
  const reloadInbox = useCallback(async () => {
    const items = await client.inbox();
    setPending([...new Set(items.map((i) => i.thread_id))]);
  }, []);

  useEffect(() => {
    void client.agents().then((list) => {
      setAgents(list);
      setAgentsLoaded(true);
      setAgent((a) => a || list[0]?.name || "");
    });
    void client.me().then(setMe);
    void client.appConfig().then((c) => setSchedulesEnabled(c.schedules.enabled));
    void reloadInbox();
  }, [reloadInbox]);

  useEffect(() => {
    void reload();
  }, [reload]);

  // The user's stream keeps the thread list and the inbox current (runs in other tabs, schedules). On each
  // (re)connection it says `ready`: the lists are loaded again then, so nothing is missed in between.
  const archivedRef = useRef(showArchived);
  archivedRef.current = showArchived;
  const reloadRef = useRef(reload);
  reloadRef.current = reload;
  useEffect(() => {
    const source = new EventSource(client.userStreamUrl(), { withCredentials: true });
    source.onmessage = (message) => {
      const event = JSON.parse(message.data) as UserEvent;
      if (event.type === "ready") {
        void reloadRef.current();
        void reloadInbox();
      } else if (event.type.startsWith("inbox.")) {
        void reloadInbox();
      } else if ("thread" in event) {
        const thread = event.thread;
        const gone = event.type === "thread.deleted" || thread.archived !== archivedRef.current;
        setThreads((list) => {
          const others = list.filter((t) => t.id !== thread.id);
          return gone ? others : [{ ...list.find((t) => t.id === thread.id), ...thread }, ...others];
        });
      }
    };
    return () => source.close();
  }, [reloadInbox]);

  const select = (id: string | null) => {
    setDraft(null);
    navigate(id);
    if (isNarrow()) setSidebar(false);
  };
  useShortcuts({
    "new-chat": () => {
      select(null);
      focusMessageBox();
    },
    search: () => {
      setSidebar(true);
      setTimeout(() => document.querySelector<HTMLInputElement>('input[aria-label="Search chats"]')?.focus(), 0);
    },
    "focus-message": focusMessageBox,
  });
  const created = (id: string) => {
    setDraft(null);
    navigate(id);
  };
  const changed = useCallback(
    (thread: Thread) => {
      setThreads((list) => list.map((t) => (t.id === thread.id ? { ...t, ...thread } : t)));
      void reloadInbox();
    },
    [reloadInbox],
  );

  const openThread = current ? threads.find((t) => t.id === current) : undefined;
  const openAgent = openThread && (agents.find((a) => a.name === openThread.agent_id)?.title ?? openThread.agent_id);
  const sidebarButtons = (
    <>
      <button className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100" aria-label="Open sidebar" onClick={() => setSidebar(true)}>
        <PanelLeft className="size-5" />
      </button>
      <button
        className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100"
        aria-label="New chat"
        title={`New chat (${HINTS["new-chat"]})`}
        onClick={() => select(null)}
      >
        <SquarePen className="size-5" />
      </button>
    </>
  );

  return (
    <div className="relative flex h-full">
      {sidebar && (
        <>
          <div className="fixed inset-0 z-30 bg-black/20 md:hidden" onClick={() => setSidebar(false)} aria-hidden />
          <div className="fixed inset-y-0 left-0 z-40 md:static md:z-auto">
            <Sidebar
              threads={threads}
              showArchived={showArchived}
              current={current}
              me={me}
              pending={pending.length}
              onSelect={select}
              onOpenPending={() => pending[0] && select(pending[0])}
              schedules={schedulesEnabled}
              onSchedules={onSchedules}
              onOpenSchedules={() => {
                go("/schedules");
                if (isNarrow()) setSidebar(false);
              }}
              onShare={setSharing}
              onRename={async (id, title) => {
                await client.renameThread(id, title);
                void reload();
              }}
              onArchive={async (id, archived) => {
                await client.archiveThread(id, archived);
                if (id === current) navigate(null);
                void reload();
              }}
              onDelete={async (id) => {
                await client.deleteThread(id);
                if (id === current) navigate(null);
                void reload();
                void reloadInbox();
              }}
              onToggleArchived={() => setShowArchived(!showArchived)}
              onCollapse={() => setSidebar(false)}
              onSignOut={async () => {
                await client.logout();
                onSignOut();
              }}
            />
          </div>
        </>
      )}
      <main className="relative flex min-w-0 flex-1 flex-col">
        {(openAgent || !sidebar) && (
          // Floats over the conversation, which scrolls under it and fades out; the agent's name in an open chat.
          <div className="pointer-events-none absolute inset-x-0 top-0 z-10 flex h-12 items-center gap-1 bg-linear-to-b from-white to-transparent px-3">
            {!sidebar && <div className="pointer-events-auto flex gap-1">{sidebarButtons}</div>}
            {openAgent && <span className="truncate px-1 text-sm font-medium text-zinc-700">{openAgent}</span>}
            {openThread && (
              <button
                className="pointer-events-auto ml-auto rounded-lg p-2 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900"
                aria-label="Share chat"
                title="Share"
                onClick={() => setSharing(openThread.id)}
              >
                <Share className="size-4" />
              </button>
            )}
          </div>
        )}
        {sharing && (
          <ShareDialog
            threadId={sharing}
            title={threads.find((t) => t.id === sharing)?.title ?? ""}
            onClose={() => setSharing(null)}
          />
        )}
        <div className="min-h-0 flex-1">
          {onSchedules ? (
            <Schedules
              path={path}
              agents={agents}
              onOpenChat={select}
              onDescribe={(name) => {
                setAgent(name);
                setDraft("Create a schedule: ");
                navigate(null);
              }}
            />
          ) : (
            <ThreadView
              key={current ?? "new"}
              threadId={current}
              agents={agents}
              agentsLoaded={agentsLoaded}
              agent={agent}
              onAgentChange={setAgent}
              onCreated={created}
              onThreadChange={changed}
              draft={current ? null : draft}
            />
          )}
        </div>
      </main>
    </div>
  );
}
