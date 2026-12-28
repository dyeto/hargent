import type { Me } from "@hargent/react";
import { useEffect, useState } from "react";
import { client } from "../client";
import { PasswordForm } from "../components/Auth";
import { ErrorText, message, PageHeader, Section } from "./ui";

/** The signed-in user's account: who they are, and their password (local accounts). */
export function Account() {
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    client.me().then(setMe, (e) => setError(message(e)));
  }, []);

  return (
    <>
      <PageHeader title="Account" />
      <ErrorText error={error} />
      {me && (
        <div className="space-y-4">
          <Section title="Profile">
            <dl className="grid grid-cols-[6rem_1fr] gap-y-1 text-sm">
              <dt className="text-zinc-500">Name</dt>
              <dd>{me.name || "—"}</dd>
              <dt className="text-zinc-500">Email</dt>
              <dd>{me.email}</dd>
              <dt className="text-zinc-500">Role</dt>
              <dd>{me.roles.includes("admin") ? "Admin" : "User"}</dd>
            </dl>
          </Section>
          <Section title="Password">
            {me.has_password ? (
              <div className="max-w-sm">
                <PasswordForm onDone={() => setSaved(true)} />
                {saved && <p className="mt-2 text-sm text-emerald-700">Password changed.</p>}
              </div>
            ) : (
              <p className="text-sm text-zinc-600">You sign in with single sign-on: your password is managed there.</p>
            )}
          </Section>
        </div>
      )}
    </>
  );
}
