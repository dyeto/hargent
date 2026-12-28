import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { client } from "../client";

function Card({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  return (
    <div className="grid h-full place-items-center bg-zinc-50 p-4">
      <div className="w-full max-w-sm rounded-2xl border border-zinc-200 bg-white p-6 shadow-sm">
        <h1 className="text-xl font-semibold">{title}</h1>
        <p className="mt-1 mb-5 text-sm text-zinc-500">{subtitle}</p>
        {children}
      </div>
    </div>
  );
}

function Field(props: { label: string; type?: string; value: string; onChange: (v: string) => void; hint?: string }) {
  return (
    <label className="mb-3 block text-sm">
      <span className="mb-1 block font-medium text-zinc-700">{props.label}</span>
      <input
        className="w-full rounded-lg border border-zinc-300 px-3 py-2 outline-none focus:border-zinc-900"
        type={props.type ?? "text"}
        value={props.value}
        onChange={(e) => props.onChange(e.target.value)}
        required
      />
      {props.hint && <span className="mt-1 block text-xs text-zinc-400">{props.hint}</span>}
    </label>
  );
}

function useSubmit(action: () => Promise<unknown>, onDone: () => void) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await action();
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };
  return { error, busy, submit };
}

function Submit({ busy, label, error }: { busy: boolean; label: string; error: string | null }) {
  return (
    <>
      {error && <p className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{error}</p>}
      <button
        className="w-full rounded-lg bg-zinc-900 py-2 text-sm font-medium text-white disabled:opacity-50"
        disabled={busy}
      >
        {busy ? "…" : label}
      </button>
    </>
  );
}

/** Change one's password: at first sign-in after an admin set it, and in Settings → Account. */
export function PasswordForm({ onDone, label = "Change password" }: { onDone: () => void; label?: string }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const { error, busy, submit } = useSubmit(async () => {
    if (next !== repeat) throw new Error("The new passwords do not match.");
    await client.changePassword(current, next);
    setCurrent("");
    setNext("");
    setRepeat("");
  }, onDone);
  return (
    <form onSubmit={submit}>
      <Field label="Current password" type="password" value={current} onChange={setCurrent} />
      <Field label="New password" type="password" value={next} onChange={setNext} hint="At least 10 characters." />
      <Field label="Repeat the new password" type="password" value={repeat} onChange={setRepeat} />
      <Submit busy={busy} label={label} error={error} />
    </form>
  );
}

export function ChoosePassword({ onDone, onSignOut }: { onDone: () => void; onSignOut: () => void }) {
  return (
    <Card title="Choose your password" subtitle="An admin set your password. Choose your own to continue.">
      <PasswordForm onDone={onDone} label="Save and continue" />
      <button
        className="mt-3 w-full text-center text-sm text-zinc-500 hover:text-zinc-900"
        onClick={async () => {
          await client.logout();
          onSignOut();
        }}
      >
        Sign out
      </button>
    </Card>
  );
}

export function Setup({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState("");
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const { error, busy, submit } = useSubmit(() => client.setup(token, email, name, password), onDone);
  return (
    <Card title="Welcome to Hargent" subtitle="Create the first admin account.">
      <form onSubmit={submit}>
        <Field label="Setup token" value={token} onChange={setToken} hint="Printed in the server logs." />
        <Field label="Name" value={name} onChange={setName} />
        <Field label="Email" type="email" value={email} onChange={setEmail} />
        <Field label="Password" type="password" value={password} onChange={setPassword} hint="At least 10 characters." />
        <Submit busy={busy} label="Create admin" error={error} />
      </form>
    </Card>
  );
}

type Method = { name: string; kind: "redirect" | "credentials"; title: string };

/** The enabled login methods: a button per identity provider, the form for local accounts. */
export function Login({ onDone }: { onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [methods, setMethods] = useState<Method[] | null>(null);
  const [redirectError] = useState(() => new URLSearchParams(location.search).get("login_error"));
  const { error, busy, submit } = useSubmit(() => client.login(email, password), onDone);

  useEffect(() => {
    if (redirectError) history.replaceState(null, "", location.pathname);
    client.authMethods().then((r) => setMethods(r.methods), () => setMethods([]));
  }, []);

  const redirects = methods?.filter((m) => m.kind === "redirect") ?? [];
  const local = methods?.some((m) => m.name === "local");
  const next = encodeURIComponent(location.pathname === "/" ? "/" : location.pathname);
  return (
    <Card title="Sign in" subtitle={local ? "Use your Hargent account." : "Use your company account."}>
      {redirectError && <p className="mb-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700">{redirectError}</p>}
      {redirects.map((m) => (
        <a
          key={m.name}
          href={`/auth/${encodeURIComponent(m.name)}/start?next=${next}`}
          className="mb-2 block w-full rounded-lg border border-zinc-300 py-2 text-center text-sm font-medium hover:bg-zinc-50"
        >
          {m.title}
        </a>
      ))}
      {redirects.length > 0 && local && (
        <div className="my-4 flex items-center gap-3 text-xs text-zinc-400">
          <span className="h-px flex-1 bg-zinc-200" /> or <span className="h-px flex-1 bg-zinc-200" />
        </div>
      )}
      {local && (
        <form onSubmit={submit}>
          <Field label="Email" type="email" value={email} onChange={setEmail} />
          <Field label="Password" type="password" value={password} onChange={setPassword} />
          <Submit busy={busy} label="Sign in" error={error} />
        </form>
      )}
    </Card>
  );
}
