import type { Me, Thread } from "@hargent/react";
import {
  Archive,
  ArchiveRestore,
  Clock,
  LogOut,
  MoreHorizontal,
  Share,
  PanelLeft,
  Pencil,
  Search,
  Settings,
  SquarePen,
  Trash2,
} from "lucide-react";
import { go } from "../lib/router";
import { HINTS } from "../lib/shortcuts";
import { useEffect, useMemo, useRef, useState } from "react";

type Props = {
  threads: Thread[];
  showArchived: boolean;
  current: string | null;
  me: Me | null;
  pending: number;
  onSelect: (id: string | null) => void;
  onOpenPending: () => void;
  /** Schedules are on: the *Scheduled* entry shows. */
  schedules: boolean;
  onSchedules: boolean;
  onOpenSchedules: () => void;
  onRename: (id: string, title: string) => void;
  onShare: (id: string) => void;
  onArchive: (id: string, archived: boolean) => void;
  onDelete: (id: string) => void;
  onToggleArchived: () => void;
  onCollapse: () => void;
  onSignOut: () => void;
};

const GROUPS = ["Today", "Yesterday", "Previous 7 days", "Previous 30 days", "Older"] as const;

function groupOf(updatedAt: string, now: Date): (typeof GROUPS)[number] {
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const t = new Date(updatedAt).getTime();
  const day = 86_400_000;
  if (t >= startOfToday) return "Today";
  if (t >= startOfToday - day) return "Yesterday";
  if (t >= startOfToday - 7 * day) return "Previous 7 days";
  if (t >= startOfToday - 30 * day) return "Previous 30 days";
  return "Older";
}

export function Sidebar(props: Props) {
  const [query, setQuery] = useState("");
  const groups = useMemo(() => {
    const now = new Date();
    const q = query.trim().toLowerCase();
    const visible = props.threads
      .filter((t) => !q || t.title.toLowerCase().includes(q))
      .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
    return GROUPS.map((g) => ({ name: g, threads: visible.filter((t) => groupOf(t.updated_at, now) === g) })).filter(
      (g) => g.threads.length > 0,
    );
  }, [props.threads, query]);

  return (
    <aside className="flex h-full w-64 shrink-0 flex-col bg-zinc-50" aria-label="Conversations">
      <div className="flex items-center justify-between py-3 pr-3 pl-5">
        <span className="font-semibold">Hargent</span>
        <button className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-200" aria-label="Close sidebar" onClick={props.onCollapse}>
          <PanelLeft className="size-5" />
        </button>
      </div>
      <div className="px-3 pb-2">
        <button
          className="group flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-zinc-100"
          onClick={() => props.onSelect(null)}
        >
          <SquarePen className="size-4 shrink-0" /> New chat
          <Kbd keys={HINTS["new-chat"]} />
        </button>
        <label className="group flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-zinc-500 focus-within:bg-white hover:bg-zinc-100">
          <Search className="size-4 shrink-0" />
          <input
            className="w-full bg-transparent outline-none placeholder:text-zinc-500"
            placeholder="Search chats"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search chats"
          />
          <Kbd keys={HINTS.search} />
        </label>
        {props.schedules && (
          <button
            className={`flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm ${props.onSchedules ? "bg-zinc-200" : "hover:bg-zinc-100"}`}
            onClick={props.onOpenSchedules}
          >
            <Clock className="size-4 shrink-0" /> Scheduled
          </button>
        )}
        {props.pending > 0 && (
          <button
            className="mt-1 flex w-full items-center justify-between rounded-lg px-2 py-1.5 text-sm text-amber-900 hover:bg-amber-50"
            onClick={props.onOpenPending}
          >
            <span>Waiting for you</span>
            <span className="rounded-full bg-amber-500 px-1.5 text-xs font-medium text-white">{props.pending}</span>
          </button>
        )}
      </div>
      <nav className="flex-1 overflow-y-auto px-2 pb-2">
        {props.showArchived && <div className="px-2 pt-2 pb-1 text-xs font-medium text-zinc-500">Archived</div>}
        {groups.map((g) => (
          <section key={g.name} className="mb-2">
            {!props.showArchived && <h3 className="px-2 pt-3 pb-1 text-xs font-medium text-zinc-500">{g.name}</h3>}
            {g.threads.map((t) => (
              <ThreadRow key={t.id} thread={t} active={t.id === props.current} archived={props.showArchived} {...props} />
            ))}
          </section>
        ))}
        {groups.length === 0 && (
          <p className="px-2 py-3 text-sm text-zinc-400">{query ? "No matching chats" : props.showArchived ? "No archived chats" : "No chats yet"}</p>
        )}
      </nav>
      <div className="border-t border-zinc-200 p-2">
        <button
          className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm text-zinc-600 hover:bg-zinc-100"
          onClick={props.onToggleArchived}
        >
          <Archive className="size-4" /> {props.showArchived ? "Back to chats" : "Archived chats"}
        </button>
        <UserMenu me={props.me} onSignOut={props.onSignOut} />
      </div>
    </aside>
  );
}

function ThreadRow(props: Props & { thread: Thread; active: boolean; archived: boolean }) {
  const { thread: t } = props;
  const [menu, setMenu] = useState(false);
  const [editing, setEditing] = useState(false);
  const [title, setTitle] = useState(t.title);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenu(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menu]);

  if (editing) {
    const save = () => {
      setEditing(false);
      const next = title.trim();
      if (next && next !== t.title) props.onRename(t.id, next);
      else setTitle(t.title);
    };
    return (
      <input
        autoFocus
        className="w-full rounded-lg border border-zinc-300 bg-white px-2 py-1.5 text-sm outline-none"
        value={title}
        onChange={(e) => setTitle(e.target.value)}
        onBlur={save}
        onKeyDown={(e) => {
          if (e.key === "Enter") save();
          if (e.key === "Escape") {
            setTitle(t.title);
            setEditing(false);
          }
        }}
        aria-label="Chat title"
      />
    );
  }

  const item = "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-zinc-100";
  return (
    <div
      className={`group relative flex items-center rounded-lg ${props.active ? "bg-zinc-200" : "hover:bg-zinc-100"}`}
      ref={menuRef}
    >
      <button className="flex min-w-0 flex-1 items-center gap-2 px-2 py-1.5 text-left text-sm" onClick={() => props.onSelect(t.id)}>
        {t.schedule_id && <Clock className="size-3.5 shrink-0 text-zinc-400" aria-label="Scheduled" />}
        <span className="truncate">{t.title}</span>
        {t.status === "interrupted" && <span className="size-2 shrink-0 rounded-full bg-amber-500" title="Needs approval" />}
      </button>
      <button
        className={`mr-1 rounded-md p-1 text-zinc-500 hover:text-zinc-900 ${menu ? "block" : "hidden group-hover:block"}`}
        aria-label={`Options for ${t.title}`}
        aria-haspopup="menu"
        aria-expanded={menu}
        onClick={() => setMenu(!menu)}
      >
        <MoreHorizontal className="size-4" />
      </button>
      {menu && (
        <div role="menu" className="absolute top-8 right-0 z-20 w-40 rounded-xl border border-zinc-200 bg-white p-1 shadow-lg">
          <button role="menuitem" className={item} onClick={() => (setMenu(false), props.onShare(t.id))}>
            <Share className="size-4" /> Share
          </button>
          <button role="menuitem" className={item} onClick={() => (setMenu(false), setEditing(true))}>
            <Pencil className="size-4" /> Rename
          </button>
          <button role="menuitem" className={item} onClick={() => (setMenu(false), props.onArchive(t.id, !props.archived))}>
            {props.archived ? <ArchiveRestore className="size-4" /> : <Archive className="size-4" />}
            {props.archived ? "Unarchive" : "Archive"}
          </button>
          <button role="menuitem" className={`${item} text-red-600`} onClick={() => (setMenu(false), props.onDelete(t.id))}>
            <Trash2 className="size-4" /> Delete
          </button>
        </div>
      )}
    </div>
  );
}

function UserMenu({ me, onSignOut }: { me: Me | null; onSignOut: () => void }) {
  const [open, setOpen] = useState(false);
  const name = me?.name || me?.email || "";
  const initials = name
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");
  return (
    <div className="relative">
      {open && (
        <div role="menu" className="absolute bottom-11 left-0 z-20 w-full rounded-xl border border-zinc-200 bg-white p-1 shadow-lg">
          <div className="truncate px-2 py-1.5 text-xs text-zinc-500">{me?.email}</div>
          <button
            role="menuitem"
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-zinc-100"
            onClick={() => go("/settings")}
          >
            <Settings className="size-4" /> Settings
          </button>
          <button
            role="menuitem"
            className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-zinc-100"
            onClick={onSignOut}
          >
            <LogOut className="size-4" /> Sign out
          </button>
        </div>
      )}
      <button
        className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-sm hover:bg-zinc-100"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span className="grid size-7 place-items-center rounded-full bg-zinc-800 text-xs font-medium text-white">{initials || "?"}</span>
        <span className="truncate">{name}</span>
      </button>
    </div>
  );
}

/** A shortcut hint, shown on hover (and while searching). */
function Kbd({ keys }: { keys: string }) {
  return (
    <kbd className="ml-auto hidden shrink-0 font-sans text-xs text-zinc-400 group-hover:inline group-focus-within:inline">
      {keys}
    </kbd>
  );
}
