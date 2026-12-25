import type { ToolCallMessagePartComponent } from "@assistant-ui/react";
import { HargentApiError, pendingFor } from "@hargent/react";
import { Check, ChevronDown, Loader2, Pencil, Wrench, X } from "lucide-react";
import { useState } from "react";
import { useThread } from "./threadContext";

/** Any tool call: status, arguments, result, and the approval card when an inbox item is pending. */
export const ToolCard: ToolCallMessagePartComponent = ({ toolCallId, toolName, args, result, isError }) => {
  const { state } = useThread();
  const item = pendingFor(state, toolCallId);
  const status = state.tools[toolCallId]?.status ?? "pending";
  const [open, setOpen] = useState(false);

  const icon =
    status === "running" ? <Loader2 className="size-4 animate-spin" />
    : isError ? <X className="size-4 text-red-600" />
    : status === "done" ? <Check className="size-4 text-emerald-600" />
    : <Wrench className="size-4 text-zinc-400" />;

  return (
    <div className="my-2 rounded-xl border border-zinc-200 bg-zinc-50 text-sm">
      <button className="flex w-full items-center gap-2 px-3 py-2 text-left" onClick={() => setOpen(!open)}>
        {icon}
        <span className="font-mono text-xs">{toolName}</span>
        <span className="ml-auto text-xs text-zinc-400">{item ? "waiting for approval" : status}</span>
        <ChevronDown className={`size-4 text-zinc-400 transition ${open ? "rotate-180" : ""}`} />
      </button>
      {(open || item) && (
        <div className="border-t border-zinc-200 px-3 py-2">
          <pre className="overflow-x-auto text-xs text-zinc-600">{JSON.stringify(args, null, 2)}</pre>
          {result !== undefined && (
            <pre className={`mt-2 max-h-60 overflow-auto rounded bg-white p-2 text-xs ${isError ? "text-red-700" : ""}`}>
              {typeof result === "string" ? result : JSON.stringify(result, null, 2)}
            </pre>
          )}
        </div>
      )}
      {item && <Approval itemId={item.item_id} args={args} allowed={item.allowed_decisions} message={item.message} />}
    </div>
  );
};

function Approval(props: { itemId: string; args: unknown; allowed: string[]; message: string | null }) {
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
    <div className="border-t border-amber-200 bg-amber-50 px-3 py-2">
      {props.message && <p className="mb-2 text-xs text-amber-900">{props.message}</p>}
      {mode === "edit" && (
        <textarea
          className="mb-2 h-28 w-full rounded-lg border border-zinc-300 bg-white p-2 font-mono text-xs"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
        />
      )}
      {mode === "respond" && (
        <input
          className="mb-2 w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-xs"
          placeholder="Tell the agent what to do instead"
          value={text}
          onChange={(e) => setText(e.target.value)}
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
          <button className={`${btn}`} onClick={() => setMode("buttons")}>
            Back
          </button>
        )}
      </div>
      {error && <p className="mt-2 text-xs text-red-700">{error}</p>}
    </div>
  );
}
