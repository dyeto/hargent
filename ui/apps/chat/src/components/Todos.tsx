import type { Todo } from "@hargent/react";
import { Check, ChevronDown, Circle, ListTodo, Loader2 } from "lucide-react";
import { useState } from "react";

/** The agent's todo list, above the message box: progress on one line, the items when open. */
export function Todos({ todos, running }: { todos: Todo[]; running: boolean }) {
  const [open, setOpen] = useState(true);
  if (!todos.length) return null;
  const done = todos.filter((t) => t.status === "completed").length;
  const current = todos.find((t) => t.status === "in_progress");

  return (
    <div className="mb-2 rounded-xl border border-zinc-200 bg-white text-sm">
      <button
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-zinc-600 hover:text-zinc-900"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
      >
        <ListTodo className="size-4 shrink-0" />
        <span className="font-medium">Plan</span>
        <span className="text-xs text-zinc-500">
          {done} of {todos.length} done
        </span>
        {!open && current && <span className="truncate text-xs text-zinc-500">· {current.content}</span>}
        <ChevronDown className={`ml-auto size-4 shrink-0 transition ${open ? "" : "-rotate-90"}`} />
      </button>
      {open && (
        <ul className="max-h-48 space-y-1 overflow-y-auto px-3 pb-2">
          {todos.map((t, i) => (
            <li key={i} className="flex items-start gap-2">
              <TodoMark status={t.status} running={running} />
              <span className={t.status === "completed" ? "text-zinc-400 line-through" : "text-zinc-800"}>{t.content}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TodoMark({ status, running }: { status: Todo["status"]; running: boolean }) {
  const box = "mt-0.5 size-3.5 shrink-0";
  if (status === "completed") return <Check className={`${box} text-emerald-600`} aria-label="Done" />;
  if (status === "in_progress")
    return running ? (
      <Loader2 className={`${box} animate-spin text-zinc-500`} aria-label="In progress" />
    ) : (
      <Circle className={`${box} fill-zinc-400 text-zinc-400`} aria-label="In progress" />
    );
  return <Circle className={`${box} text-zinc-300`} aria-label="To do" />;
}
