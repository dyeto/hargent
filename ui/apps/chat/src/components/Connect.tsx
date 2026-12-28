import { HargentApiError } from "@hargent/react";
import { ExternalLink, KeyRound, Plug } from "lucide-react";
import { useState } from "react";
import { client } from "../client";

const CONNECTED = "hargent:mcp-connected";

function errorText(err: unknown) {
  return err instanceof HargentApiError ? err.message : String(err);
}

/** Sign in to a per-user MCP server in a popup; resolves once the callback page reports success. */
async function signIn(server: string): Promise<void> {
  // Opened before the request so the browser treats it as a reaction to the click.
  const popup = window.open("", "hargent-connect", "popup,width=520,height=700");
  try {
    const url = await client.startConnect(server);
    if (popup) popup.location.href = url;
    else window.open(url, "_blank");
  } catch (err) {
    popup?.close();
    throw err;
  }
  await new Promise<void>((resolve, reject) => {
    const onMessage = (e: MessageEvent) => {
      if (e.origin !== location.origin || e.data?.type !== CONNECTED || e.data.server !== server) return;
      done();
      resolve();
    };
    const timer = window.setInterval(() => {
      if (popup?.closed) {
        done();
        reject(new Error("The sign-in window was closed before the account was connected."));
      }
    }, 500);
    const done = () => {
      window.removeEventListener("message", onMessage);
      window.clearInterval(timer);
    };
    window.addEventListener("message", onMessage);
  });
}

/** The way to connect one account: a sign-in button (OAuth) or a key field. */
export function ConnectAccount({
  server,
  title,
  authType,
  helpUrl,
  onConnected,
}: {
  server: string;
  title: string;
  authType: "oauth" | "api_key";
  helpUrl?: string;
  onConnected: () => void;
}) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      onConnected();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const button =
    "inline-flex items-center gap-1.5 rounded-full bg-zinc-900 px-3 py-1.5 text-sm text-white hover:bg-zinc-700 disabled:opacity-50";
  return (
    <div>
      {authType === "oauth" ? (
        <button className={button} disabled={busy} onClick={() => run(() => signIn(server))}>
          <Plug className="size-3.5" /> {busy ? "Waiting for the sign-in…" : `Connect ${title}`}
        </button>
      ) : (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (key.trim()) void run(() => client.saveKey(server, key.trim()));
          }}
        >
          <input
            type="password"
            autoComplete="off"
            aria-label={`${title} API key`}
            placeholder="API key"
            className="min-w-0 flex-1 rounded-full border border-zinc-300 bg-white px-3 py-1.5 text-sm outline-none focus:border-zinc-500"
            value={key}
            onChange={(e) => setKey(e.target.value)}
          />
          <button className={button} disabled={busy || !key.trim()}>
            <KeyRound className="size-3.5" /> Save
          </button>
          {helpUrl && (
            <a className="inline-flex items-center gap-1 text-xs text-zinc-600 underline" href={helpUrl} target="_blank" rel="noreferrer">
              Get a key <ExternalLink className="size-3" />
            </a>
          )}
        </form>
      )}
      {error && <p className="mt-2 text-xs text-red-700">{error}</p>}
    </div>
  );
}

/** In the chat: the agent needs an account the user has not connected yet. */
export function ConnectCard({
  server,
  title,
  authType,
  helpUrl,
  onAnswer,
}: {
  server: string;
  title: string;
  authType: "oauth" | "api_key";
  helpUrl?: string;
  onAnswer: (value: "connected" | "declined") => void;
}) {
  return (
    <div className="my-3 rounded-2xl border border-zinc-200 bg-zinc-50 px-4 py-3 text-sm">
      <p className="mb-1 flex items-center gap-1.5 text-xs font-medium text-zinc-600">
        <Plug className="size-3.5" /> Connection needed
      </p>
      <p className="mb-3">
        {authType === "oauth"
          ? `Connect your ${title} account to continue. The agent will act as you.`
          : `Enter your ${title} API key to continue. The agent will act as you.`}
      </p>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <ConnectAccount server={server} title={title} authType={authType} helpUrl={helpUrl} onConnected={() => onAnswer("connected")} />
        </div>
        <button className="rounded-full px-3 py-1.5 text-sm text-zinc-600 hover:bg-zinc-200" onClick={() => onAnswer("declined")}>
          Not now
        </button>
      </div>
    </div>
  );
}
