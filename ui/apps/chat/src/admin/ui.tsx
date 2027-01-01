import { HargentApiError } from "@hargent/react";
import { ArrowLeft, Plus, X } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { answerConfirm, type ConfirmRequest, onConfirm } from "../lib/confirm";
import { go } from "../lib/router";
import type { Source } from "./api";

export const input =
  "w-full rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-zinc-500 disabled:bg-zinc-50 disabled:text-zinc-500";
export const select = `field ${input}`;
export const button = "rounded-lg px-3 py-1.5 text-sm disabled:opacity-40";
export const primary = `${button} bg-zinc-900 text-white hover:bg-zinc-700`;
export const secondary = `${button} border border-zinc-300 bg-white hover:bg-zinc-50`;
export const danger = `${button} text-red-700 hover:bg-red-50`;

export function message(err: unknown): string {
  return err instanceof HargentApiError ? err.message : String(err);
}

export function PageHeader(props: { title: string; back?: string; action?: ReactNode; children?: ReactNode }) {
  return (
    <div className="mb-6">
      {props.back && (
        <button className="mb-3 flex items-center gap-1 text-sm text-zinc-500 hover:text-zinc-900" onClick={() => go(props.back!)}>
          <ArrowLeft className="size-4" /> Back
        </button>
      )}
      <div className="flex items-center justify-between gap-3">
        <h1 className="text-xl font-semibold">{props.title}</h1>
        {props.action}
      </div>
      {props.children}
    </div>
  );
}

export function AddButton({ label, to }: { label: string; to: string }) {
  return (
    <button className={`${primary} flex items-center gap-1`} onClick={() => go(to)}>
      <Plus className="size-4" /> {label}
    </button>
  );
}

export function SourceBadge({ source }: { source: Source }) {
  if (source === "admin") return null;
  return <Badge>{{ code: "Code", file: "hargent.yaml", plugin: "Plugin" }[source]}</Badge>;
}

export function Badge({ children, tone = "zinc" }: { children: ReactNode; tone?: "zinc" | "amber" | "red" | "green" }) {
  const tones = {
    zinc: "bg-zinc-100 text-zinc-600",
    amber: "bg-amber-100 text-amber-800",
    red: "bg-red-100 text-red-700",
    green: "bg-emerald-100 text-emerald-800",
  };
  return <span className={`shrink-0 rounded px-1.5 py-0.5 text-xs ${tones[tone]}`}>{children}</span>;
}

/** `agent`: an agent declared in code, where MCP servers, skills and access can still be added. */
export function ReadOnlyNotice({ source, agent }: { source: Source; agent?: boolean }) {
  if (source === "admin") return null;
  return (
    <p className="mb-4 rounded-lg bg-zinc-100 px-3 py-2 text-sm text-zinc-600">
      {source === "plugin"
        ? "Installed by a plugin: read-only here. Fill in its values and enable it on the plugin's page (Settings → Plugins)."
        : `Declared in ${source === "code" ? "code" : "hargent.yaml"}: read-only here${agent ? ", except the MCP servers and skills you add and who may use it" : ""}.`}
    </p>
  );
}

export function List({ children, empty }: { children: ReactNode[]; empty: string }) {
  if (children.length === 0) return <p className="text-sm text-zinc-500">{empty}</p>;
  return <div className="divide-y divide-zinc-200 rounded-xl border border-zinc-200 bg-white">{children}</div>;
}

export function Row(props: { onClick?: () => void; title: ReactNode; meta?: ReactNode; badges?: ReactNode; actions?: ReactNode }) {
  return (
    <div
      className={`flex items-center gap-3 px-4 py-3 ${props.onClick ? "cursor-pointer hover:bg-zinc-50" : ""}`}
      onClick={props.onClick}
    >
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2 text-sm font-medium">
          <span className="truncate">{props.title}</span>
          {props.badges}
        </div>
        {props.meta && <div className="mt-0.5 truncate text-xs text-zinc-500">{props.meta}</div>}
      </div>
      {props.actions}
    </div>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div>
      <label className="block">
        <span className="mb-1 block text-sm font-medium">{label}</span>
        {children}
      </label>
      {hint && <p className="mt-1 text-xs text-zinc-500">{hint}</p>}
    </div>
  );
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4 rounded-xl border border-zinc-200 bg-white p-4">
      <h2 className="text-sm font-semibold">{title}</h2>
      {children}
    </section>
  );
}

export function ErrorText({ error }: { error: string | null }) {
  return error ? <p className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p> : null;
}

/** Editable list of strings, one input per row. */
export function StringList(props: {
  values: string[];
  onChange: (values: string[]) => void;
  placeholder?: string;
  disabled?: boolean;
  listId?: string;
}) {
  const { values, onChange } = props;
  return (
    <div className="space-y-2">
      {values.map((v, i) => (
        <div key={i} className="flex gap-2">
          <input
            className={input}
            value={v}
            list={props.listId}
            placeholder={props.placeholder}
            disabled={props.disabled}
            onChange={(e) => onChange(values.map((x, j) => (j === i ? e.target.value : x)))}
          />
          {!props.disabled && (
            <button type="button" aria-label="Remove" className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100" onClick={() => onChange(values.filter((_, j) => j !== i))}>
              <X className="size-4" />
            </button>
          )}
        </div>
      ))}
      {!props.disabled && (
        <button type="button" className="flex items-center gap-1 text-sm text-zinc-600 hover:text-zinc-900" onClick={() => onChange([...values, ""])}>
          <Plus className="size-4" /> Add
        </button>
      )}
    </div>
  );
}

/** Editable list of key/value pairs (headers). */
export function Pairs(props: {
  values: [string, string][];
  onChange: (values: [string, string][]) => void;
  keyPlaceholder: string;
  valuePlaceholder: string;
  disabled?: boolean;
}) {
  const { values, onChange } = props;
  const set = (i: number, k: 0 | 1, v: string) =>
    onChange(values.map((pair, j) => (j === i ? ((k === 0 ? [v, pair[1]] : [pair[0], v]) as [string, string]) : pair)));
  return (
    <div className="space-y-2">
      {values.map(([k, v], i) => (
        <div key={i} className="flex gap-2">
          <input className={input} value={k} placeholder={props.keyPlaceholder} disabled={props.disabled} onChange={(e) => set(i, 0, e.target.value)} />
          <input className={input} value={v} placeholder={props.valuePlaceholder} disabled={props.disabled} onChange={(e) => set(i, 1, e.target.value)} />
          {!props.disabled && (
            <button type="button" aria-label="Remove" className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100" onClick={() => onChange(values.filter((_, j) => j !== i))}>
              <X className="size-4" />
            </button>
          )}
        </div>
      ))}
      {!props.disabled && (
        <button type="button" className="flex items-center gap-1 text-sm text-zinc-600 hover:text-zinc-900" onClick={() => onChange([...values, ["", ""]])}>
          <Plus className="size-4" /> Add
        </button>
      )}
    </div>
  );
}

export function Toggle(props: { label: string; hint?: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean }) {
  return (
    <label className="flex items-start gap-2 text-sm">
      <input
        type="checkbox"
        className="mt-0.5 size-4 accent-zinc-900"
        checked={props.checked}
        disabled={props.disabled}
        onChange={(e) => props.onChange(e.target.checked)}
      />
      <span>
        {props.label}
        {props.hint && <span className="block text-xs text-zinc-500">{props.hint}</span>}
      </span>
    </label>
  );
}

export function ToolTags({ tags }: { tags: string[] }) {
  if (tags.includes("@read_only")) return <Badge tone="green">read-only</Badge>;
  return (
    <>
      <Badge tone="amber">write</Badge>
      {tags.includes("@destructive") && <Badge tone="red">destructive</Badge>}
    </>
  );
}

/** A dialog over the page: Esc or a click outside closes it. */
export function Modal(props: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const { onClose } = props;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !e.defaultPrevented && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/30 p-4" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={props.title}
        className={`max-h-[90vh] w-full overflow-y-auto rounded-2xl bg-white p-5 shadow-xl ${props.wide ? "max-w-xl" : "max-w-md"}`}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="mb-4 flex items-center justify-between gap-3">
          <h2 className="font-medium">{props.title}</h2>
          <button className="rounded-lg p-1 text-zinc-500 hover:bg-zinc-100" aria-label="Close" onClick={onClose}>
            <X className="size-5" />
          </button>
        </div>
        {props.children}
      </div>
    </div>
  );
}

/** The app's confirmation dialog, mounted once: `confirmAction()` opens it. */
export function ConfirmDialog() {
  const [request, setRequest] = useState<ConfirmRequest | null>(null);
  useEffect(() => onConfirm(setRequest), []);
  useEffect(() => {
    if (!request) return;
    // Escape cancels this dialog only, not a dialog under it.
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      answerConfirm(false);
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [request]);
  if (!request) return null;
  return (
    <Modal title={request.title} onClose={() => answerConfirm(false)}>
      {request.message && <p className="text-sm text-zinc-600">{request.message}</p>}
      <div className="mt-5 flex justify-end gap-2">
        <button className={secondary} onClick={() => answerConfirm(false)}>
          Cancel
        </button>
        <button autoFocus className={`${button} bg-red-600 text-white hover:bg-red-700`} onClick={() => answerConfirm(true)}>
          {request.action}
        </button>
      </div>
    </Modal>
  );
}

/** Tabs over the parts of a page. */
export function Tabs<T extends string>(props: { tabs: readonly { id: T; label: string }[]; value: T; onChange: (id: T) => void }) {
  return (
    <div role="tablist" className="mb-4 flex gap-1 border-b border-zinc-200">
      {props.tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={props.value === t.id}
          className={`-mb-px border-b-2 px-3 py-2 text-sm ${props.value === t.id ? "border-zinc-900 font-medium text-zinc-900" : "border-transparent text-zinc-500 hover:text-zinc-900"}`}
          onClick={() => props.onChange(t.id)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}
