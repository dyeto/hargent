import type { ShareLink } from "@hargent/react";
import { ExternalLink, MessageSquare, Trash2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { client } from "../client";
import { CopyLink, shareUrl } from "../components/Share";
import { confirmAction } from "../lib/confirm";
import { go } from "../lib/router";
import { ErrorText, List, message, PageHeader } from "./ui";

/** The chats the user shared by link; deleting a link stops access to it. */
export function SharedLinks() {
  const [links, setLinks] = useState<ShareLink[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => client.shares().then(setLinks, (e) => setError(message(e))), []);
  useEffect(() => {
    void reload();
  }, [reload]);
  const icon = "rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900";

  return (
    <>
      <PageHeader title="Shared links">
        <p className="mt-1 text-sm text-zinc-500">Chats you shared by link. Delete a link to stop access.</p>
      </PageHeader>
      <ErrorText error={error} />
      {links && (
        <List empty="You have not shared any chat.">
          {links.map((s) => (
            <div key={s.token} className="flex items-center gap-3 px-4 py-3">
              <div className="min-w-0 flex-1">
                <p className="truncate text-sm font-medium">{s.title}</p>
                <p className="text-xs text-zinc-500">
                  Shared {new Date(s.created_at).toLocaleDateString()}
                  {Date.parse(s.updated_at) - Date.parse(s.created_at) > 60_000 &&
                    ` · updated ${new Date(s.updated_at).toLocaleDateString()}`}
                </p>
              </div>
              <CopyLink token={s.token} className={`${icon} flex items-center gap-1 text-xs`} />
              <a className={icon} href={shareUrl(s.token)} target="_blank" rel="noreferrer" aria-label="Open shared chat" title="Open shared chat">
                <ExternalLink className="size-4" />
              </a>
              <button className={icon} aria-label="Go to chat" title="Go to chat" onClick={() => go(`/c/${encodeURIComponent(s.thread_id)}`)}>
                <MessageSquare className="size-4" />
              </button>
              <button
                className={`${icon} hover:text-red-700`}
                aria-label="Delete link"
                title="Delete link"
                onClick={async () => {
                  if (!(await confirmAction({ title: `Stop sharing '${s.title}'?`, message: "The link will no longer open.", action: "Stop sharing" }))) return;
                  try {
                    await client.unshare(s.thread_id);
                    await reload();
                  } catch (e) {
                    setError(message(e));
                  }
                }}
              >
                <Trash2 className="size-4" />
              </button>
            </div>
          ))}
        </List>
      )}
    </>
  );
}
