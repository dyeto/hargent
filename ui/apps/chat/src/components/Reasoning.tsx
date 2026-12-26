import { type ReasoningMessagePartComponent, useAuiState } from "@assistant-ui/react";
import type { TurnInfo } from "@hargent/react";
import { ChevronRight } from "lucide-react";
import { type PropsWithChildren, useState } from "react";

/** The model's reasoning: one collapsed line ("Thinking…", then "Thought for 4s"). */
export function ReasoningGroup({ children }: PropsWithChildren) {
  const [open, setOpen] = useState(false);
  const streaming = useAuiState((s) => s.message.status?.type === "running");
  const hasText = useAuiState((s) => s.message.content.some((p) => p.type === "text" || p.type === "tool-call"));
  const ms = useAuiState((s) => (s.message.metadata?.custom as TurnInfo | undefined)?.reasoningMs);
  const thinking = streaming && !hasText;
  const label = thinking ? "Thinking…" : ms !== undefined ? `Thought for ${Math.max(1, Math.round(ms / 1000))}s` : "Thoughts";

  return (
    <div className="my-2 text-sm">
      <button
        className="flex items-center gap-1.5 py-1 text-zinc-500 hover:text-zinc-900"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        <span className={thinking ? "shimmer" : ""}>{label}</span>
        <ChevronRight className={`size-3.5 transition ${open ? "rotate-90" : ""}`} />
      </button>
      {open && <div className="mt-1 border-l border-zinc-200 pl-3 text-zinc-500 whitespace-pre-wrap">{children}</div>}
    </div>
  );
}

export const ReasoningText: ReasoningMessagePartComponent = ({ text }) => <p className="my-1">{text}</p>;
