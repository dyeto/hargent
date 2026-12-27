import { useCallback, useEffect, useState } from "react";
import { admin, type AdminUser } from "./api";
import { Badge, ErrorText, Field, input, List, message, PageHeader, primary, Row, secondary, Section, Toggle } from "./ui";

export function Users() {
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: "", email: "", password: "", admin: false });

  const reload = useCallback(() => admin.users().then(setUsers, (e) => setError(message(e))), []);
  useEffect(() => {
    void reload();
  }, [reload]);

  const act = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
      await reload();
    } catch (e) {
      setError(message(e));
    }
  };

  return (
    <>
      <PageHeader
        title="Users"
        action={
          !adding && (
            <button className={primary} onClick={() => setAdding(true)}>
              Add user
            </button>
          )
        }
      />
      {adding && (
        <div className="mb-4">
          <Section title="New user">
            <Field label="Name">
              <input className={input} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </Field>
            <Field label="Email">
              <input className={input} type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
            </Field>
            <Field label="Password" hint="At least 10 characters">
              <input className={input} type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
            </Field>
            <Toggle label="Admin" checked={form.admin} onChange={(v) => setForm({ ...form, admin: v })} />
            <div className="flex gap-2">
              <button
                className={primary}
                disabled={!form.email || !form.password}
                onClick={() =>
                  act(async () => {
                    await admin.createUser(form);
                    setAdding(false);
                    setForm({ name: "", email: "", password: "", admin: false });
                  })
                }
              >
                Create
              </button>
              <button className={secondary} onClick={() => setAdding(false)}>
                Cancel
              </button>
            </div>
          </Section>
        </div>
      )}
      <ErrorText error={error} />
      {users && (
        <List empty="No users.">
          {users.map((u) => (
            <Row
              key={u.id}
              title={u.name || u.email}
              meta={u.email}
              badges={
                <>
                  {u.admin && <Badge>Admin</Badge>}
                  {u.disabled && <Badge tone="red">Disabled</Badge>}
                </>
              }
              actions={
                <div className="flex shrink-0 gap-1">
                  <button className={secondary} onClick={() => act(() => admin.updateUser(u.id, { admin: !u.admin }))}>
                    {u.admin ? "Remove admin" : "Make admin"}
                  </button>
                  <button className={secondary} onClick={() => act(() => admin.updateUser(u.id, { disabled: !u.disabled }))}>
                    {u.disabled ? "Enable" : "Disable"}
                  </button>
                </div>
              }
            />
          ))}
        </List>
      )}
    </>
  );
}
