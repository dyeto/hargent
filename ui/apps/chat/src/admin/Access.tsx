import { useEffect, useState } from "react";
import { admin, type AdminAgent, type AdminUser, type AgentAccess as Access, type Group } from "./api";
import { ErrorText, message, primary, Section } from "./ui";

/** Who may use an agent: every user, or only chosen groups and users. Saved on its own (no new version). */
export function AgentAccess({ agent, onSaved }: { agent: AdminAgent; onSaved: (a: AdminAgent) => void }) {
  const [access, setAccess] = useState<Access>(agent.access);
  const [groups, setGroups] = useState<Group[]>([]);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    admin.groups().then(setGroups, () => {});
    admin.users().then((all) => setUsers(all.filter((u) => !u.admin)), () => {});
  }, []);
  useEffect(() => setAccess(agent.access), [agent]);

  const changed = JSON.stringify(access) !== JSON.stringify(agent.access);
  const toggle = (key: "groups" | "users", id: string) => {
    setSaved(false);
    const list = access[key];
    setAccess({ ...access, [key]: list.includes(id) ? list.filter((x) => x !== id) : [...list, id] });
  };
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const body = access.everyone ? { everyone: true, groups: [], users: [] } : access;
      onSaved(await admin.setAgentAccess(agent.name, body));
      setSaved(true);
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section title="Access">
      <div className="space-y-1.5 text-sm" role="radiogroup" aria-label="Who can use this agent">
        <label className="flex items-center gap-2">
          <input type="radio" checked={access.everyone} onChange={() => (setSaved(false), setAccess({ ...access, everyone: true }))} />
          Everyone
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" checked={!access.everyone} onChange={() => (setSaved(false), setAccess({ ...access, everyone: false }))} />
          Only chosen groups and users
        </label>
      </div>
      {!access.everyone && (
        <div className="grid gap-4 sm:grid-cols-2">
          <Choices
            title="Groups"
            empty="No groups yet: create them in Groups."
            items={groups.map((g) => ({ id: g.id, label: g.name, detail: `${g.members.length} member${g.members.length === 1 ? "" : "s"}` }))}
            chosen={access.groups}
            onToggle={(id) => toggle("groups", id)}
          />
          <Choices
            title="Users"
            empty="No users other than admins."
            items={users.map((u) => ({ id: u.id, label: u.name || u.email, detail: u.email }))}
            chosen={access.users}
            onToggle={(id) => toggle("users", id)}
          />
        </div>
      )}
      <p className="text-xs text-zinc-500">Admins can use every agent.</p>
      <ErrorText error={error} />
      <div className="flex items-center gap-3">
        <button className={primary} disabled={busy || !changed} onClick={save}>
          Save access
        </button>
        {saved && !changed && <span className="text-sm text-emerald-700">Saved.</span>}
      </div>
    </Section>
  );
}

function Choices(props: {
  title: string;
  empty: string;
  items: { id: string; label: string; detail: string }[];
  chosen: string[];
  onToggle: (id: string) => void;
}) {
  return (
    <fieldset>
      <legend className="mb-1 text-xs font-medium text-zinc-600">{props.title}</legend>
      {props.items.length === 0 ? (
        <p className="text-xs text-zinc-500">{props.empty}</p>
      ) : (
        <div className="max-h-48 space-y-1 overflow-y-auto rounded-lg border border-zinc-200 p-2">
          {props.items.map((item) => (
            <label key={item.id} className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={props.chosen.includes(item.id)} onChange={() => props.onToggle(item.id)} />
              <span className="truncate">{item.label}</span>
              <span className="truncate text-xs text-zinc-400">{item.detail}</span>
            </label>
          ))}
        </div>
      )}
    </fieldset>
  );
}
