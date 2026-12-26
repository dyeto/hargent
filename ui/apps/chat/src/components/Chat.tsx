import type { AgentInfo, Thread } from "@hargent/react";
import { LogOut, MessageSquare, Plus, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { client } from "../client";
import { ThreadView } from "./ThreadView";

export function Chat({ onSignOut }: { onSignOut: () => void }) {
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [agent, setAgent] = useState<string>("");
  const [threads, setThreads] = useState<Thread[]>([]);
  const [current, setCurrent] = useState<string | null>(null);

  const reload = useCallback(async () => setThreads(await client.threads()), []);

  useEffect(() => {
    void client.agents().then((list) => {
      setAgents(list);
      setAgent((a) => a || list[0]?.name || "");
    });
    void reload();
  }, [reload]);

  const select = (id: string | null) => setCurrent(id);
  const created = (id: string) => {
    setCurrent(id);
    void reload();
  };
  const changed = useCallback(
    (thread: Thread) => setThreads((list) => list.map((t) => (t.id === thread.id ? { ...t, ...thread } : t))),
    [],
  );

  return (
    <div className="flex h-full">
      <aside className="flex w-64 shrink-0 flex-col border-r border-zinc-200 bg-zinc-50">
        <div className="flex items-center justify-between p-3">
          <span className="font-semibold">Hargent</span>
          <button className="rounded-lg p-1.5 hover:bg-zinc-200" title="New chat" onClick={() => select(null)}>
            <Plus className="size-4" />
          </button>
        </div>
        {agents.length > 1 && (
          <select
            className="mx-3 mb-2 rounded-lg border border-zinc-300 bg-white px-2 py-1 text-sm"
            value={agent}
            onChange={(e) => setAgent(e.target.value)}
          >
            {agents.map((a) => (
              <option key={a.name} value={a.name}>
                {a.title}
              </option>
            ))}
          </select>
        )}
        <nav className="flex-1 overflow-y-auto px-2">
          {threads.map((t) => (
            <div
              key={t.id}
              className={`group flex cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-sm ${
                t.id === current ? "bg-zinc-200" : "hover:bg-zinc-100"
              }`}
              onClick={() => select(t.id)}
            >
              <MessageSquare className="size-3.5 shrink-0 text-zinc-400" />
              <span className="flex-1 truncate">{t.title}</span>
              {t.status === "interrupted" && <span className="size-2 rounded-full bg-amber-500" title="Needs approval" />}
              <button
                className="hidden text-zinc-400 group-hover:block hover:text-red-600"
                title="Delete"
                onClick={async (e) => {
                  e.stopPropagation();
                  await client.deleteThread(t.id);
                  if (t.id === current) setCurrent(null);
                  void reload();
                }}
              >
                <Trash2 className="size-3.5" />
              </button>
            </div>
          ))}
        </nav>
        <button
          className="flex items-center gap-2 border-t border-zinc-200 p-3 text-sm text-zinc-500 hover:text-zinc-900"
          onClick={async () => {
            await client.logout();
            onSignOut();
          }}
        >
          <LogOut className="size-4" /> Sign out
        </button>
      </aside>
      <main className="min-w-0 flex-1">
        <ThreadView
          key={current ?? "new"}
          threadId={current}
          agent={agent}
          onCreated={created}
          onThreadChange={changed}
        />
      </main>
    </div>
  );
}
