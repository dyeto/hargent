import { useEffect, useState } from "react";
import { admin, type LoginMethodInfo } from "./api";
import { ErrorText, List, message, PageHeader } from "./ui";

/** The enabled login methods (read-only: they come from hargent.yaml, env or code). */
export function SignIn() {
  const [methods, setMethods] = useState<LoginMethodInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    admin.loginMethods().then(setMethods, (e) => setError(message(e)));
  }, []);
  return (
    <>
      <PageHeader title="Sign-in">
        <p className="mt-1 text-sm text-zinc-500">
          How users sign in. Set in <code>hargent.yaml</code> (<code>login</code>) or with <code>HARGENT_OIDC_*</code>.
        </p>
      </PageHeader>
      <ErrorText error={error} />
      {methods && (
        <List empty="No login method.">
          {methods.map((m) => (
            <div key={m.name} className="px-4 py-3">
              <p className="text-sm font-medium">
                {m.title} <code className="ml-1 text-xs font-normal text-zinc-500">{m.name}</code>
              </p>
              {m.issuer ? (
                <dl className="mt-1 grid grid-cols-[6rem_1fr] gap-x-3 gap-y-0.5 text-xs text-zinc-600">
                  <dt className="text-zinc-400">Issuer</dt>
                  <dd className="truncate">{m.issuer}</dd>
                  <dt className="text-zinc-400">Client ID</dt>
                  <dd className="truncate">{m.client_id}</dd>
                  <dt className="text-zinc-400">Scopes</dt>
                  <dd>{m.scopes?.join(" ")}</dd>
                  <dt className="text-zinc-400">Redirect URI</dt>
                  <dd className="truncate">
                    {location.origin}/auth/{m.name}/callback
                  </dd>
                </dl>
              ) : (
                <p className="text-xs text-zinc-500">Accounts with a password stored in Hargent.</p>
              )}
            </div>
          ))}
        </List>
      )}
    </>
  );
}
