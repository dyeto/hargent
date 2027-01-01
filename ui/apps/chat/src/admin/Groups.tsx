import { useCallback, useEffect, useState } from "react";
import { confirmAction } from "../lib/confirm";
import { admin, type Group } from "./api";
import { type Choice, personChoice, SearchPicker, searchUsers } from "./Pickers";
import { danger, ErrorText, Field, input, List, message, Modal, PageHeader, primary, Row, secondary } from "./ui";

const PAGE = 100;
const members = (n: number) => `${n} member${n === 1 ? "" : "s"}`;

type Draft = { id?: string; name: string; description: string; members: Choice[] };

/** Groups of users, made by hand, to give access to agents. */
export function Groups() {
  const [groups, setGroups] = useState<Group[] | null>(null);
  const [query, setQuery] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(
    () => admin.searchGroups(query.trim(), PAGE).then(setGroups, (e) => setError(message(e))),
    [query],
  );
  useEffect(() => {
    const timer = setTimeout(() => void reload(), 200);
    return () => clearTimeout(timer);
  }, [reload]);

  const open = async (g: Group) => {
    setError(null);
    try {
      const detail = await admin.group(g.id);
      setDraft({ id: g.id, name: detail.name, description: detail.description, members: detail.members.map(personChoice) });
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <>
      <PageHeader
        title="Groups"
        action={
          <button className={primary} onClick={() => setDraft({ name: "", description: "", members: [] })}>
            Add group
          </button>
        }
      >
        <p className="mt-1 text-sm text-zinc-500">Groups of users, to choose who can use an agent.</p>
      </PageHeader>
      <input className={`${input} mb-3`} placeholder="Search groups" aria-label="Search groups" value={query} onChange={(e) => setQuery(e.target.value)} />
      <ErrorText error={error} />
      {groups && (
        <>
          <List empty={query ? "No matching group." : "No groups yet."}>
            {groups.map((g) => (
              <Row key={g.id} onClick={() => void open(g)} title={g.name} meta={[g.description, members(g.members.length)].filter(Boolean).join(" · ")} />
            ))}
          </List>
          {groups.length === PAGE && <p className="mt-2 text-xs text-zinc-500">Showing the first {PAGE} groups: search to find others.</p>}
        </>
      )}
      {draft && (
        <GroupModal
          draft={draft}
          onClose={() => setDraft(null)}
          onSaved={() => {
            setDraft(null);
            void reload();
          }}
        />
      )}
    </>
  );
}

function GroupModal({ draft: initial, onClose, onSaved }: { draft: Draft; onClose: () => void; onSaved: () => void }) {
  const [draft, setDraft] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const act = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      onSaved();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const save = () =>
    act(() => admin.saveGroup({ name: draft.name, description: draft.description, members: draft.members.map((m) => m.id) }, draft.id));

  return (
    <Modal title={draft.id ? "Edit group" : "New group"} onClose={onClose} wide>
      <Field label="Name">
        <input className={input} autoFocus value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} />
      </Field>
      <Field label="Description">
        <input className={input} value={draft.description} onChange={(e) => setDraft({ ...draft, description: e.target.value })} />
      </Field>
      <div className="mb-4">
        <SearchPicker
          label={`Members (${draft.members.length})`}
          placeholder="Add a user"
          chosen={draft.members}
          search={searchUsers}
          onAdd={(u) => setDraft({ ...draft, members: [...draft.members, u] })}
          onRemove={(id) => setDraft({ ...draft, members: draft.members.filter((m) => m.id !== id) })}
        />
      </div>
      <ErrorText error={error} />
      <div className="flex justify-between">
        <div className="flex gap-2">
          <button className={primary} disabled={busy || !draft.name.trim()} onClick={save}>
            {draft.id ? "Save" : "Create"}
          </button>
          <button className={secondary} onClick={onClose}>
            Cancel
          </button>
        </div>
        {draft.id && (
          <button
            className={danger}
            disabled={busy}
            onClick={async () => (await confirmAction({ title: `Delete group '${draft.name}'?`, action: "Delete" })) && act(() => admin.deleteGroup(draft.id!))}
          >
            Delete
          </button>
        )}
      </div>
    </Modal>
  );
}
