import type { ModelChoice } from "@hargent/react";
import { Check, ChevronDown } from "lucide-react";
import { useEffect, useRef, useState } from "react";

/** `tag`: a short badge next to the label in the menu, e.g. "Default". */
export type PickerOption = { value: string; label: string; description?: string; tag?: string };

/** A compact dropdown for the composer: the current choice, and a menu that opens above it. */
export function Picker(props: {
  label: string;
  value: string;
  options: PickerOption[];
  onChange: (value: string) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const current = props.options.find((o) => o.value === props.value);

  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div className="relative" ref={ref}>
      <button
        type="button"
        className="flex max-w-48 items-center gap-1 rounded-full px-2.5 py-1.5 text-sm text-zinc-600 hover:bg-zinc-100"
        aria-label={props.label}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="truncate">{current?.label ?? props.value}</span>
        <ChevronDown className="size-3.5 shrink-0" />
      </button>
      {open && (
        <div
          role="menu"
          aria-label={props.label}
          className="absolute right-0 bottom-full z-30 mb-2 max-h-80 w-72 overflow-y-auto rounded-xl border border-zinc-200 bg-white p-1 shadow-lg"
        >
          {props.options.map((o) => (
            <button
              key={o.value}
              type="button"
              role="menuitemradio"
              aria-checked={o.value === props.value}
              className="flex w-full items-start gap-2 rounded-lg px-2.5 py-2 text-left hover:bg-zinc-100"
              onClick={() => {
                setOpen(false);
                if (o.value !== props.value) props.onChange(o.value);
              }}
            >
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2 text-sm">
                  <span className="truncate">{o.label}</span>
                  {o.tag && (
                    <span className="shrink-0 rounded bg-zinc-100 px-1.5 py-0.5 text-xs text-zinc-500">{o.tag}</span>
                  )}
                </span>
                {o.description && <span className="mt-0.5 line-clamp-2 block text-xs text-zinc-500">{o.description}</span>}
              </span>
              {o.value === props.value && <Check className="mt-0.5 size-4 shrink-0" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

export function modelOptions(defaultModel: ModelChoice, allowed: ModelChoice[]): PickerOption[] {
  return [defaultModel, ...allowed.filter((m) => m.ref !== defaultModel.ref)].map((m) => ({
    value: m.ref,
    label: m.title,
    tag: m.ref === defaultModel.ref ? "Default" : undefined,
  }));
}
