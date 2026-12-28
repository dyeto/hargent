import { Check, Copy, MoreHorizontal, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { client } from "../client";
import { admin, type AdminUser } from "./api";
import { Badge, ErrorText, Field, input, message, Modal, PageHeader, primary, secondary, Toggle } from "./ui";

const ALPHABET = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";

/** A random 16-character password (no look-alike characters). */
function generatePassword(): string {
  const bytes = crypto.getRandomValues(new Uint32Array(16));
  return Array.from(bytes, (b) => ALPHABET[b % ALPHABET.length]).join("");
}

const emptyForm = () => ({ name: "", email: "", password: generatePassword(), admin: false });

export function Users() {
  const [users, setUsers] = useState<AdminUser[] | null>(null);
  const [meId, setMeId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);

  const reload = useCallback(() => admin.users().then(setUsers, (e) => setError(message(e))), []);
  useEffect(() => {
    void reload();
    void client.me().then((me) => setMeId(me.id));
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
          <button className={primary} onClick={() => setAdding(true)}>
            Add user
          </button>
        }
      />
      {adding && (
        <AddUserModal
          onClose={() => setAdding(false)}
          onCreated={() => void reload()}
        />
      )}
      <ErrorText error={error} />
      {users && (
        <div className="rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-zinc-200 text-xs text-zinc-500">
              <tr>
                <th className="px-4 py-2 font-medium">Name</th>
                <th className="px-4 py-2 font-medium">Email</th>
                <th className="px-4 py-2 font-medium">Role</th>
                <th className="px-4 py-2 font-medium">Groups</th>
                <th className="px-4 py-2 font-medium">Status</th>
                <th className="px-4 py-2 font-medium">Created</th>
                <th className="w-12 px-2 py-2">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-zinc-100">
              {users.map((u) => (
                <tr key={u.id}>
                  <td className="px-4 py-2.5">
                    <span className="font-medium">{u.name || "—"}</span>
                    {u.id === meId && <span className="ml-2 text-xs text-zinc-500">(you)</span>}
                  </td>
                  <td className="px-4 py-2.5 text-zinc-600">{u.email}</td>
                  <td className="px-4 py-2.5">{u.admin ? "Admin" : "User"}</td>
                  <td className="px-4 py-2.5">
                    <span className="flex flex-wrap gap-1">
                      {u.groups.map((g) => (
                        <Badge key={g.id}>{g.name}</Badge>
                      ))}
                    </span>
                  </td>
                  <td className="px-4 py-2.5">
                    {u.disabled ? <Badge tone="red">Disabled</Badge> : <Badge tone="green">Active</Badge>}
                  </td>
                  <td className="px-4 py-2.5 text-zinc-600">
                    <time dateTime={u.created_at} title={new Date(u.created_at).toLocaleString()}>
                      {new Date(u.created_at).toLocaleDateString()}
                    </time>
                  </td>
                  <td className="px-2 py-2.5 text-right">
                    {u.id !== meId && (
                      <UserMenu
                        user={u}
                        onRole={() => act(() => admin.updateUser(u.id, { admin: !u.admin }))}
                        onStatus={() => act(() => admin.updateUser(u.id, { disabled: !u.disabled }))}
                      />
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

/** Row actions: change the role, disable or enable. */
function UserMenu(props: { user: AdminUser; onRole: () => void; onStatus: () => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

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

  const item = "flex w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-zinc-100";
  return (
    <div className="relative inline-block" ref={ref}>
      <button
        className="rounded-md p-1 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900"
        aria-label={`Actions for ${props.user.email}`}
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <MoreHorizontal className="size-4" />
      </button>
      {open && (
        <div role="menu" className="absolute top-8 right-0 z-20 w-40 rounded-xl border border-zinc-200 bg-white p-1 shadow-lg">
          <button role="menuitem" className={item} onClick={() => (setOpen(false), props.onRole())}>
            {props.user.admin ? "Remove admin" : "Make admin"}
          </button>
          <button
            role="menuitem"
            className={`${item} ${props.user.disabled ? "" : "text-red-600"}`}
            onClick={() => (setOpen(false), props.onStatus())}
          >
            {props.user.disabled ? "Enable" : "Disable"}
          </button>
        </div>
      )}
    </div>
  );
}

/** Add a user; then show the email and password to send them (they choose their own at first sign-in). */
function AddUserModal({ onClose, onCreated }: { onClose: () => void; onCreated: () => void }) {
  const [form, setForm] = useState(emptyForm);
  const [created, setCreated] = useState<{ email: string; password: string } | null>(null);
  const [copied, setCopied] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const copy = async (what: string, text: string) => {
    await navigator.clipboard.writeText(text);
    setCopied(what);
    setTimeout(() => setCopied(null), 1500);
  };
  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      await admin.createUser(form);
      setCreated({ email: form.email, password: form.password });
      onCreated();
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  if (created)
    return (
      <Modal title="User created" onClose={onClose}>
        <p className="mb-3 text-sm text-zinc-600">Send these to the user. They choose their own password at first sign-in.</p>
        {[
          ["Email", created.email],
          ["Password", created.password],
        ].map(([label, value]) => (
          <Field key={label} label={label!}>
            <div className="flex gap-2">
              <input className={`${input} font-mono`} readOnly value={value} onFocus={(e) => e.target.select()} />
              <button className={secondary} aria-label={`Copy ${label!.toLowerCase()}`} title="Copy" onClick={() => copy(label!, value!)}>
                {copied === label ? <Check className="size-4" /> : <Copy className="size-4" />}
              </button>
            </div>
          </Field>
        ))}
        <button
          className={`${secondary} mb-4 flex items-center gap-1.5`}
          onClick={() => copy("both", `Email: ${created.email}\nPassword: ${created.password}`)}
        >
          {copied === "both" ? <Check className="size-4" /> : <Copy className="size-4" />} Copy both
        </button>
        <div className="flex justify-end">
          <button className={primary} onClick={onClose}>
            Done
          </button>
        </div>
      </Modal>
    );
  return (
    <Modal title="Add user" onClose={onClose}>
      <Field label="Name">
        <input className={input} autoFocus value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      </Field>
      <Field label="Email">
        <input className={input} type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />
      </Field>
      <Field label="Password" hint="Generated; you can type another (at least 10 characters). The user chooses their own at first sign-in.">
        <div className="flex gap-2">
          <input
            className={`${input} font-mono`}
            autoComplete="new-password"
            spellCheck={false}
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
          />
          <button className={secondary} aria-label="New password" title="New password" onClick={() => setForm({ ...form, password: generatePassword() })}>
            <RefreshCw className="size-4" />
          </button>
        </div>
      </Field>
      <Toggle label="Admin" checked={form.admin} onChange={(v) => setForm({ ...form, admin: v })} />
      <ErrorText error={error} />
      <div className="mt-4 flex gap-2">
        <button className={primary} disabled={busy || !form.email || !form.password} onClick={create}>
          Create
        </button>
        <button className={secondary} onClick={onClose}>
          Cancel
        </button>
      </div>
    </Modal>
  );
}
