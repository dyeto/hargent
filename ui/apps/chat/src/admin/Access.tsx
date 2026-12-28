import { useCallback, useEffect, useState } from "react";
import { admin, type AdminAgent, type NamedAccess } from "./api";
import { type Choice, personChoice, SearchPicker, searchGroups, searchUsers } from "./Pickers";
import { ErrorText, message, primary, Section } from "./ui";

type Draft = { everyone: boolean; groups: Choice[]; users: Choice[] };

const toDraft = (a: NamedAccess): Draft => ({
  everyone: a.everyone,
  groups: a.groups.map((g) => ({ id: g.id, label: g.name })),
  users: a.users.map(personChoice),
});
const key = (d: Draft) => JSON.stringify([d.everyone, d.groups.map((g) => g.id), d.users.map((u) => u.id)]);

/** Who may use an agent: every user, or only chosen groups and users. Saved on its own (no new version). */
export function AgentAccess({ agent, onSaved }: { agent: AdminAgent; onSaved: (a: AdminAgent) => void }) {
  const [stored, setStored] = useState<Draft | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    () =>
      admin.agentAccess(agent.name).then(
        (a) => {
          setStored(toDraft(a));
          setDraft(toDraft(a));
        },
        (e) => setError(message(e)),
      ),
    [agent.name],
  );
  useEffect(() => {
    void load();
  }, [load]);

  if (!draft || !stored) return <ErrorText error={error} />;
  const change = (patch: Partial<Draft>) => {
    setSaved(false);
    setDraft({ ...draft, ...patch });
  };
  const changed = key(draft) !== key(stored);
  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const body = draft.everyone
        ? { everyone: true, groups: [], users: [] }
        : { everyone: false, groups: draft.groups.map((g) => g.id), users: draft.users.map((u) => u.id) };
      onSaved(await admin.setAgentAccess(agent.name, body));
      await load();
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
          <input type="radio" checked={draft.everyone} onChange={() => change({ everyone: true })} />
          Everyone
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" checked={!draft.everyone} onChange={() => change({ everyone: false })} />
          Only chosen groups and users
        </label>
      </div>
      {!draft.everyone && (
        <div className="grid gap-4 sm:grid-cols-2">
          <SearchPicker
            label="Groups"
            placeholder="Add a group"
            chosen={draft.groups}
            search={searchGroups}
            onAdd={(g) => change({ groups: [...draft.groups, g] })}
            onRemove={(id) => change({ groups: draft.groups.filter((g) => g.id !== id) })}
          />
          <SearchPicker
            label="Users"
            placeholder="Add a user"
            chosen={draft.users}
            search={searchUsers}
            onAdd={(u) => change({ users: [...draft.users, u] })}
            onRemove={(id) => change({ users: draft.users.filter((u) => u.id !== id) })}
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
