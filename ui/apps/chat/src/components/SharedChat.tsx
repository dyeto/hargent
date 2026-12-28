import { AssistantRuntimeProvider, ThreadPrimitive } from "@assistant-ui/react";
import { fromHistory, HargentApiError, type HargentThread, type SharedChat as Shared, useHargentRuntime } from "@hargent/react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { client } from "../client";
import { ToolsContext } from "../lib/tools";
import { Login } from "./Auth";
import { ThreadContext } from "./threadContext";
import { AssistantMessage, ReadOnlyContext, UserMessage } from "./ThreadView";

const nothing = async () => {};

/** A chat shared by link (`/s/<token>`): read-only, for signed-in users or anyone (public links). */
export function SharedChat({ token }: { token: string }) {
  const [chat, setChat] = useState<Shared | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [signIn, setSignIn] = useState(false);

  const load = useCallback(() => {
    setSignIn(false);
    client.sharedChat(token).then(setChat, (e) => {
      if (e instanceof HargentApiError && e.status === 401) setSignIn(true);
      else setError(e instanceof HargentApiError ? e.message : String(e));
    });
  }, [token]);
  useEffect(load, [load]);
  useEffect(() => {
    if (chat) document.title = `${chat.title} · Hargent`;
  }, [chat]);

  if (signIn) return <Login onDone={load} />;
  if (error)
    return (
      <div className="grid h-full place-items-center p-6 text-center">
        <div>
          <p className="text-sm text-zinc-600">{error}</p>
          <a className="mt-3 inline-block text-sm underline" href="/">
            Open Hargent
          </a>
        </div>
      </div>
    );
  if (!chat) return <div className="grid h-full place-items-center text-zinc-400">Loading…</div>;
  return <Transcript chat={chat} />;
}

function Transcript({ chat }: { chat: Shared }) {
  const thread = useMemo((): HargentThread => {
    const state = fromHistory(
      {
        id: chat.token,
        agent_id: chat.agent.name,
        agent_version: 0,
        title: chat.title,
        status: "idle",
        model_override: null,
        last_seq: 0,
        archived: false,
        created_at: chat.created_at,
        updated_at: chat.updated_at,
      },
      chat.messages,
      [],
      {},
      chat.todos,
    );
    return { state, connection: "idle", send: nothing, cancel: nothing, answer: nothing, cancelInbox: nothing, regenerate: nothing, edit: nothing, rate: nothing };
  }, [chat]);
  const runtime = useHargentRuntime(thread.state, { onSend: nothing, onCancel: nothing, onRegenerate: nothing });
  const tools = useMemo(() => Object.fromEntries(chat.tools.map((t) => [t.name, t])), [chat]);

  return (
    <ReadOnlyContext.Provider value={true}>
      <ThreadContext.Provider value={thread}>
        <ToolsContext.Provider value={tools}>
          <AssistantRuntimeProvider runtime={runtime}>
            <ThreadPrimitive.Root className="h-full overflow-y-auto">
              <div className="mx-auto w-full max-w-3xl px-4 py-8">
                <header className="mb-6 border-b border-zinc-200 pb-4">
                  <h1 className="text-xl font-semibold">{chat.title}</h1>
                  <p className="mt-1 text-sm text-zinc-500">
                    Shared chat with {chat.agent.title} · {new Date(chat.updated_at).toLocaleDateString()}
                  </p>
                </header>
                <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
                <footer className="mt-8 border-t border-zinc-200 pt-4 text-center text-xs text-zinc-500">
                  A read-only copy of a chat, shared by link. <a className="underline" href="/">Open Hargent</a>
                </footer>
              </div>
            </ThreadPrimitive.Root>
          </AssistantRuntimeProvider>
        </ToolsContext.Provider>
      </ThreadContext.Provider>
    </ReadOnlyContext.Provider>
  );
}
