import { HargentApiError, type ShareLink } from "@hargent/react";
import { Check, Copy, Link2, X } from "lucide-react";
import { useEffect, useState } from "react";
import { client } from "../client";

export const shareUrl = (token: string) => `${location.origin}/s/${encodeURIComponent(token)}`;

/** Copy a chat's link to the clipboard, with a check mark for a moment. */
export function CopyLink({ token, className }: { token: string; className?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      className={className ?? "flex items-center gap-1.5 rounded-lg border border-zinc-300 px-3 py-1.5 text-sm hover:bg-zinc-50"}
      aria-label="Copy link"
      onClick={async () => {
        await navigator.clipboard.writeText(shareUrl(token));
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      }}
    >
      {copied ? <Check className="size-4" /> : <Copy className="size-4" />} {copied ? "Copied" : "Copy link"}
    </button>
  );
}

/** Share a chat by link: a read-only copy of the chat as it is now. */
export function ShareDialog({ threadId, title, onClose }: { threadId: string; title: string; onClose: () => void }) {
  const [share, setShare] = useState<ShareLink | null | undefined>(undefined);
  const [isPublic, setPublic] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    client.threadShare(threadId).then(
      (r) => {
        setShare(r.share);
        setPublic(r.public);
      },
      (e) => setError(String(e?.message ?? e)),
    );
  }, [threadId]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const act = async (action: () => Promise<ShareLink | null>) => {
    setBusy(true);
    setError(null);
    try {
      setShare(await action());
    } catch (e) {
      setError(e instanceof HargentApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const who = isPublic ? "Anyone with the link" : "Anyone signed in to Hargent with the link";
  const button = "rounded-lg px-3 py-1.5 text-sm disabled:opacity-40";

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/30 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="share-title"
        className="w-full max-w-md rounded-2xl bg-white p-5 shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-3 flex items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 id="share-title" className="font-medium">
              Share chat
            </h2>
            <p className="truncate text-sm text-zinc-500">{title}</p>
          </div>
          <button className="rounded-lg p-1 text-zinc-500 hover:bg-zinc-100" aria-label="Close" onClick={onClose}>
            <X className="size-5" />
          </button>
        </div>
        {share === undefined && !error && <p className="text-sm text-zinc-400">Loading…</p>}
        {share === null && (
          <>
            <p className="mb-4 text-sm text-zinc-600">
              {who} can read this chat as it is now. Messages sent later are not shared until you update the link.
            </p>
            <p className="mb-4 rounded-lg bg-amber-50 px-3 py-2 text-sm text-amber-900">
              The link shows tool results too, such as tickets, files or records the agent read for you.
            </p>
            <button className={`${button} flex items-center gap-1.5 bg-zinc-900 text-white hover:bg-zinc-700`} disabled={busy} onClick={() => act(() => client.share(threadId))}>
              <Link2 className="size-4" /> Create link
            </button>
          </>
        )}
        {share && (
          <>
            <p className="mb-3 text-sm text-zinc-600">
              {who} can read this chat as it was on {new Date(share.updated_at).toLocaleString()}.
            </p>
            <div className="mb-4 flex gap-2">
              <input className="min-w-0 flex-1 rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-1.5 text-sm" readOnly value={shareUrl(share.token)} aria-label="Link" onFocus={(e) => e.target.select()} />
              <CopyLink token={share.token} />
            </div>
            {(share.newer ?? 0) > 0 && (
              <button
                className={`${button} mb-3 w-full border border-zinc-300 hover:bg-zinc-50`}
                disabled={busy}
                onClick={() => act(() => client.share(threadId))}
              >
                Update link: adds the {share.newer} newer message{share.newer === 1 ? "" : "s"}
              </button>
            )}
            <button
              className="text-xs text-zinc-500 underline hover:text-red-700 disabled:opacity-40"
              disabled={busy}
              onClick={() => act(async () => (await client.unshare(threadId), null))}
            >
              Delete link (stops access)
            </button>
          </>
        )}
        {error && <p className="mt-3 text-sm text-red-700">{error}</p>}
      </div>
    </div>
  );
}
