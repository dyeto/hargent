import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
} from "@assistant-ui/react";
import { MarkdownTextPrimitive } from "@assistant-ui/react-markdown";
import { HargentApiError, type Thread, useHargentRuntime, useHargentThread } from "@hargent/react";
import { ArrowUp, Square } from "lucide-react";
import { useEffect, useState } from "react";
import { client } from "../client";
import { ThreadContext } from "./threadContext";
import { ToolCard } from "./ToolCard";

type Props = {
  threadId: string | null;
  agent: string;
  onCreated: (id: string) => void;
  /** Title or status of the open thread changed (pushed by its event stream). */
  onThreadChange: (thread: Thread) => void;
};

export function ThreadView({ threadId, agent, onCreated, onThreadChange }: Props) {
  const thread = useHargentThread(client, threadId);
  const current = thread.state.thread;
  useEffect(() => {
    if (current) onThreadChange(current);
  }, [current?.id, current?.title, current?.status]);
  const [sendError, setSendError] = useState<string | null>(null);
  const runtime = useHargentRuntime(thread.state, {
    onSend: async (text) => {
      setSendError(null);
      try {
        if (threadId) await thread.send(text);
        else onCreated((await client.createThread(agent, text)).thread.id);
      } catch (err) {
        setSendError(err instanceof HargentApiError ? err.message : String(err));
      }
    },
    onCancel: thread.cancel,
  });
  const interrupted = Object.keys(thread.state.inbox).length > 0;

  return (
    <ThreadContext.Provider value={thread}>
      <AssistantRuntimeProvider runtime={runtime}>
        <ThreadPrimitive.Root className="flex h-full flex-col">
          <ThreadPrimitive.Viewport className="flex-1 overflow-y-auto">
            <div className="mx-auto w-full max-w-3xl px-4 py-6">
              <ThreadPrimitive.Empty>
                <div className="mt-24 text-center">
                  <h2 className="text-2xl font-semibold">How can I help?</h2>
                  <p className="mt-2 text-sm text-zinc-500">
                    With the development model, type <code>/tools</code> or <code>/tool &lt;name&gt; {"{json}"}</code>.
                  </p>
                </div>
              </ThreadPrimitive.Empty>
              <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
              {thread.state.error && (
                <p className="my-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{thread.state.error}</p>
              )}
            </div>
          </ThreadPrimitive.Viewport>
          <div className="mx-auto w-full max-w-3xl px-4 pb-4">
            {interrupted && (
              <div className="mb-2 flex items-center justify-between rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
                <span>The agent is waiting for your decision above.</span>
                <button className="underline" onClick={() => void thread.cancelInbox()}>
                  Dismiss and continue
                </button>
              </div>
            )}
            {sendError && <p className="mb-2 text-xs text-red-700">{sendError}</p>}
            <Composer disabled={interrupted} />
          </div>
        </ThreadPrimitive.Root>
      </AssistantRuntimeProvider>
    </ThreadContext.Provider>
  );
}

function Composer({ disabled }: { disabled: boolean }) {
  return (
    <ComposerPrimitive.Root className="flex items-end gap-2 rounded-2xl border border-zinc-300 bg-white p-2 shadow-sm focus-within:border-zinc-900">
      <ComposerPrimitive.Input
        autoFocus
        disabled={disabled}
        placeholder={disabled ? "Answer the pending approval first" : "Message the agent…"}
        className="max-h-48 flex-1 resize-none bg-transparent px-2 py-1.5 text-sm outline-none"
      />
      <ThreadPrimitive.If running={false}>
        <ComposerPrimitive.Send className="grid size-8 place-items-center rounded-full bg-zinc-900 text-white disabled:opacity-30">
          <ArrowUp className="size-4" />
        </ComposerPrimitive.Send>
      </ThreadPrimitive.If>
      <ThreadPrimitive.If running>
        <ComposerPrimitive.Cancel className="grid size-8 place-items-center rounded-full bg-zinc-900 text-white">
          <Square className="size-3 fill-current" />
        </ComposerPrimitive.Cancel>
      </ThreadPrimitive.If>
    </ComposerPrimitive.Root>
  );
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="my-4 flex justify-end">
      <div className="max-w-[80%] rounded-2xl bg-zinc-100 px-4 py-2 text-sm whitespace-pre-wrap">
        <MessagePrimitive.Parts />
      </div>
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="my-4 text-sm leading-relaxed">
      <MessagePrimitive.Parts components={{ Text: MarkdownText, tools: { Fallback: ToolCard } }} />
    </MessagePrimitive.Root>
  );
}

function MarkdownText() {
  return <MarkdownTextPrimitive className="prose prose-sm max-w-none [&_pre]:overflow-x-auto" />;
}
