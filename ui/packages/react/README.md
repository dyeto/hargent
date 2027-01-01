# @hargent/react

React client for [Hargent](https://github.com/dyeto/hargent), the open-source agent harness: the API client,
the event stream of a thread, a thread store, and an [assistant-ui](https://www.assistant-ui.com) runtime.
Hargent's own chat UI is built on it.

```bash
npm install @hargent/react @assistant-ui/react react
```

## A chat in a few lines

```tsx
import { AssistantRuntimeProvider, ComposerPrimitive, MessagePrimitive, ThreadPrimitive } from "@assistant-ui/react";
import { HargentClient, useHargentRuntime, useHargentThread } from "@hargent/react";

const client = new HargentClient(); // same origin as the Hargent server

export function Chat({ threadId }: { threadId: string }) {
  const thread = useHargentThread(client, threadId);
  const runtime = useHargentRuntime(thread.state, {
    onSend: (text) => thread.send(text),
    onCancel: thread.cancel,
    onRegenerate: thread.regenerate,
  });
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root>
        <ThreadPrimitive.Viewport>
          <ThreadPrimitive.Messages components={{ UserMessage: Message, AssistantMessage: Message }} />
        </ThreadPrimitive.Viewport>
        <ComposerPrimitive.Root>
          <ComposerPrimitive.Input />
          <ComposerPrimitive.Send>Send</ComposerPrimitive.Send>
        </ComposerPrimitive.Root>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}

const Message = () => (
  <MessagePrimitive.Root>
    <MessagePrimitive.Parts />
  </MessagePrimitive.Root>
);
```

A new chat starts with `client.createThread(agent, message)`, which returns the thread and its first run;
`client.agents()` lists the agents the user may use.

## What it provides

- **`HargentClient`**: the Hargent API (sign-in, agents, threads, messages, runs, approvals, connections to
  per-user MCP servers, schedules, shared chats). It uses the session cookie and sends the CSRF header;
  errors are `HargentApiError` (`status`, `code`, `message`, `details`).
- **`useHargentThread(client, threadId)`**: loads a thread's history and pending questions and follows its
  event stream, which resumes after the last event received when the connection drops. It returns the
  thread `state` and `send`, `cancel`, `answer`, `cancelInbox`, `regenerate`, `edit` and `rate`.
- **`useHargentRuntime(state, handlers)`**: an assistant-ui runtime over that state. Answers carry text,
  reasoning and tool-call parts; the agent's todo list and each turn's usage are in
  `message.metadata.custom`.
- **Approvals and questions**: `state.inbox` holds what the agent waits for (`tool_approval`, `question`,
  `mcp_auth`); `pendingFor(state, toolCallId)` finds the one for a tool call, and
  `thread.answer(item.item_id, { type: "approve" })` answers it (`edit`, `reject` and `respond` too).
- **Lower level**: `subscribeThread` (the event stream), `reduce`, `fromHistory` and `emptyState` (the store),
  and the API types.

## Serving your app

The client calls the API at the origin it is given (the page's own by default), with the session cookie.
Serve your app from the Hargent server's origin, or proxy `/api` and `/auth` to it (the chat UI's Vite
development server does that).

## License

Apache-2.0
