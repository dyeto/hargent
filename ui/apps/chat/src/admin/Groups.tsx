import { useCallback, useEffect, useState } from "react";
import { admin, type AdminUser, type Group } from "./api";
import { ErrorText, Field, input, List, message, PageHeader, primary, Row, secondary, danger, Section } from "./ui";

const members = (n: number) => `${n} member${n === 1 ? "" : "s"}`;

type Draft = { id?: string; name: string; description: string; members: string[] };

/** Groups of users, made by hand, to give access to agents. */
export function Groups() {
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => admin.groups().then(setGroups, (e) => setError(message(e))), []);
  useEffect(() => {
    void reload();
    admin.users().then(setUsers, () => {});
  }, [reload]);

  const act = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
      setDraft(null);
      await reload();
    } catch (e) {
      setError(message(e));
    }
  };
  const name = (id: string) => {
    const u = users.find((x) => x.id === id);
    return u ? u.name || u.email : id;
  };
  const shown = users.filter((u) => `${u.name} ${u.email}`.toLowerCase().includes(filter.toLowerCase()));

  return (
    <>
      <PageHeader
        title="Groups"
        action={
          !draft && (
            <button className={primary} onClick={() => setDraft({ name: "", description: "", members: [] })}>
              Add group
            </button>
          )
        }
      >
        <p className="mt-1 text-sm text-zinc-500">Groups of users, to choose who can use an agent.</p>
      </PageHeader>
      {draft && (
        <div className="mb-4">
          <Section title={draft.id ? "Edit group" : "New group"}>
            <Field label="Name">
              <input className={input} value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
            </Field>
            <Field label="Description">
              <input className={input} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
            </Field>
            <Field label={`Members (${draft.members.length})`}>
              <input className={`${input} mb-2`} placeholder="Find a user" value={filter} onChange={(e) => setFilter(e.target.value)} />
              <div className="max-h-56 space-y-1 overflow-y-auto rounded-lg border border-zinc-200 p-2">
                {shown.map((u) => (
                  <label key={u.id} className="flex items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={draft.members.includes(u.id)}
                      onChange={() =>
                        setDraft({
                          ...draft,
                          members: draft.members.includes(u.id) ? draft.members.filter((m) => m !== u.id) : [...draft.members, u.id],
                        })
                      }
                    />
                    <span className="truncate">{u.name || u.email}</span>
                    <span className="truncate text-xs text-zinc-400">{u.email}</span>
                  </label>
                ))}
              </div>
            </Field>
            <div className="flex justify-between">
              <div className="flex gap-2">
                <button
                  className={primary}
                  disabled={!draft.name.trim()}
                  onClick={() => act(() => admin.saveGroup({ name: draft.name, description: draft.description, members: draft.members }, draft.id))}
                >
                  {draft.id ? "Save" : "Create"}
                </button>
                <button className={secondary} onClick={() => setDraft(null)}>
                  Cancel
                </button>
              </div>
              {draft.id && (
                <button
                  className={danger}
                  onClick={() => confirm(`Delete group '${draft.name}'? It leaves the agents it gives access to.`) && act(() => admin.deleteGroup(draft.id!))}
                >
                  Delete
                </button>
              )}
            </div>
          </Section>
        </div>
      )}
      <ErrorText error={error} />
      {groups && (
        <List empty="No groups yet.">
          {groups.map((g) => (
            <Row
              key={g.id}
              onClick={() => setDraft({ id: g.id, name: g.name, description: g.description, members: g.members })}
              title={g.name}
              meta={[g.description, `${members(g.members.length)}${g.members.length ? `: ${g.members.slice(0, 5).map(name).join(", ")}` : ""}${g.members.length > 5 ? "…" : ""}`]
                .filter(Boolean)
                .join(" · ")}
            />
          ))}
        </List>
      )}
    </>
  );
}
