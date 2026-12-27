import { useCallback, useEffect, useState } from "react";

/** Open thread from the URL (`/c/<thread id>`), kept in sync with browser history. */
export function useThreadRoute(): [string | null, (id: string | null) => void] {
  const read = () => {
    const match = window.location.pathname.match(/^\/c\/([^/]+)/);
    return match ? decodeURIComponent(match[1]!) : null;
  };
  const [threadId, setThreadId] = useState<string | null>(read);

  useEffect(() => {
    const onPop = () => setThreadId(read());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const navigate = useCallback((id: string | null) => {
    const path = id ? `/c/${encodeURIComponent(id)}` : "/";
    if (window.location.pathname !== path) window.history.pushState(null, "", path);
    setThreadId(id);
  }, []);

  return [threadId, navigate];
}

/** Go to an app path; listeners of `popstate` (the routes) follow. */
export function go(path: string) {
  if (window.location.pathname !== path) window.history.pushState(null, "", path);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** The current path, updated on navigation. */
export function usePath(): string {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  return path;
}
