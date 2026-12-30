import { X } from "lucide-react";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { admin, type Person } from "./api";
import { input } from "./ui";

export type Choice = { id: string; label: string; detail?: string };

/** Chosen items as chips, and a field to search and add more (results from the server, a few at a time). */
export function SearchPicker(props: {
  label: string;
  placeholder: string;
  chosen: Choice[];
  search: (q: string) => Promise<Choice[]>;
  onAdd: (item: Choice) => void;
  onRemove: (id: string) => void;
  disabled?: boolean;
  /** Show the chosen items as chips (default); false when the caller shows them itself. */
  chips?: boolean;
}) {
  const [q, setQ] = useState("");
  const [results, setResults] = useState<Choice[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<Place | null>(null);
  const { search } = props;

  useEffect(() => {
    if (!open) return;
    let stale = false;
    const timer = setTimeout(() => {
      search(q.trim()).then((items) => !stale && (setResults(items), setActive(0)), () => !stale && setResults([]));
    }, 200);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [q, open, search]);
  useEffect(() => {
    const close = (e: MouseEvent) => {
      const target = e.target as Node;
      if (!box.current?.contains(target) && !list.current?.contains(target)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  // The list floats over the page under the field (in a portal, so a scrolling modal does not clip it),
  // or above it when there is more room there; it always fits in the window.
  useLayoutEffect(() => {
    if (!open) return;
    const follow = () => {
      const r = field.current?.getBoundingClientRect();
      if (r) setPlace(placeList(r));
    };
    follow();
    window.addEventListener("resize", follow);
    window.addEventListener("scroll", follow, true);
    return () => {
      window.removeEventListener("resize", follow);
      window.removeEventListener("scroll", follow, true);
    };
  }, [open, props.chosen.length]);

  const chosen = new Set(props.chosen.map((c) => c.id));
  const shown = results.filter((r) => !chosen.has(r.id));
  const add = (item: Choice) => {
    props.onAdd(item);
    setQ("");
    setOpen(false);
  };

  return (
    <div ref={box}>
      {props.label && <p className="mb-1 text-xs font-medium text-zinc-600">{props.label}</p>}
      {props.chips !== false && props.chosen.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {props.chosen.map((c) => (
            <span key={c.id} className="flex items-center gap-1 rounded-full bg-zinc-100 py-0.5 pr-1 pl-2.5 text-sm" title={c.detail}>
              {c.label}
              {!props.disabled && (
                <button className="rounded-full p-0.5 text-zinc-500 hover:bg-zinc-200 hover:text-zinc-900" aria-label={`Remove ${c.label}`} onClick={() => props.onRemove(c.id)}>
                  <X className="size-3.5" />
                </button>
              )}
            </span>
          ))}
        </div>
      )}
      {!props.disabled && (
        <div>
          <input
            ref={field}
            className={input}
            placeholder={props.placeholder}
            aria-label={props.placeholder}
            value={q}
            onFocus={() => setOpen(true)}
            onClick={() => setOpen(true)}
            onChange={(e) => (setQ(e.target.value), setOpen(true))}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") setActive((i) => Math.min(i + 1, shown.length - 1));
              if (e.key === "ArrowUp") setActive((i) => Math.max(i - 1, 0));
              if (e.key === "Escape" && open) {
                e.preventDefault(); // closes the list, not the modal around it
                setOpen(false);
              }
              if (e.key === "Enter" && shown[active]) {
                e.preventDefault();
                add(shown[active]!);
              }
            }}
          />
          {open &&
            place &&
            createPortal(
            <div
              ref={list}
              role="listbox"
              style={place}
              className="fixed z-[60] overflow-y-auto rounded-lg border border-zinc-200 bg-white p-1 shadow-lg"
              onMouseDown={(e) => e.stopPropagation()}
            >
              {shown.length === 0 ? (
                <p className="px-2 py-1.5 text-sm text-zinc-400">{q ? "No match" : "Type to search"}</p>
              ) : (
                shown.map((item, i) => (
                  <button
                    key={item.id}
                    role="option"
                    aria-selected={i === active}
                    className={`flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm ${i === active ? "bg-zinc-100" : ""}`}
                    onMouseEnter={() => setActive(i)}
                    onClick={() => add(item)}
                  >
                    <span className="max-w-[60%] shrink-0 truncate">{item.label}</span>
                    {item.detail && (
                      <span className="min-w-0 flex-1 truncate text-xs text-zinc-400" title={item.detail}>
                        {item.detail}
                      </span>
                    )}
                  </button>
                ))
              )}
            </div>,
            document.body,
          )}
        </div>
      )}
    </div>
  );
}

type Place = { left: number; width: number; maxHeight: number; top?: number; bottom?: number };

const LIST_HEIGHT = 224; // the list's height when there is room
const GAP = 4;
const MARGIN = 8; // from the window's edges

/** Where the list goes for the field at `r`: below it, or above it when there is more room there. */
function placeList(r: DOMRect): Place {
  const below = window.innerHeight - r.bottom - GAP - MARGIN;
  const above = r.top - GAP - MARGIN;
  if (below < LIST_HEIGHT && above > below)
    return { left: r.left, width: r.width, bottom: window.innerHeight - r.top + GAP, maxHeight: Math.min(LIST_HEIGHT, above) };
  return { left: r.left, width: r.width, top: r.bottom + GAP, maxHeight: Math.min(LIST_HEIGHT, Math.max(below, 0)) };
}

export const personChoice = (u: Person): Choice => ({ id: u.id, label: u.name || u.email, detail: u.email });

/** Search users by email or name. */
export const searchUsers = async (q: string): Promise<Choice[]> => (await admin.searchUsers(q)).map(personChoice);

/** Search groups by name or description. */
export const searchGroups = async (q: string): Promise<Choice[]> =>
  (await admin.searchGroups(q)).map((g) => ({ id: g.id, label: g.name, detail: `${g.members.length} member${g.members.length === 1 ? "" : "s"}` }));
