import type { Connection } from "@hargent/react";
import { useEffect, useState } from "react";
import { client } from "../client";
import { ConnectAccount } from "../components/Connect";
import { ErrorText, List, message, PageHeader } from "./ui";

/** Every user's own accounts on per-user MCP servers: connect, disconnect. */
export function Connections() {
  const [list, setList] = useState<Connection[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => client.connections().then(setList, (e) => setError(message(e)));
  useEffect(() => {
    void load();
  }, []);
  return (
    <>
      <PageHeader title="Connections">
        <p className="mt-1 text-sm text-zinc-500">Accounts agents use on your behalf.</p>
      </PageHeader>
      <ErrorText error={error} />
      {list && (
        <List empty="No service needs your own account.">
          {list.map((c) => (
            <div key={c.server} className="px-4 py-3">
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-sm font-medium">{c.title}</p>
                  <p className="truncate text-xs text-zinc-500">
                    {c.connected
                      ? `Connected${c.last_used_at ? ` · last used ${new Date(c.last_used_at).toLocaleDateString()}` : ""}`
                      : c.description || "Not connected"}
                  </p>
                </div>
                {c.connected && (
                  <button
                    className="shrink-0 rounded-full border border-zinc-300 px-3 py-1 text-sm hover:bg-zinc-100"
                    onClick={() => client.disconnect(c.server).then(load, (e) => setError(message(e)))}
                  >
                    Disconnect
                  </button>
                )}
              </div>
              {!c.connected && (
                <div className="mt-2">
                  <ConnectAccount server={c.server} title={c.title} authType={c.auth_type} helpUrl={c.help_url} onConnected={load} />
                </div>
              )}
            </div>
          ))}
        </List>
      )}
    </>
  );
}
