import type { HargentEvent } from "./types.js";

/**
 * Subscribe to a thread's events from cursor `since`. The browser reconnects by itself and
 * sends `Last-Event-ID`, so the server resumes exactly after the last event received.
 */
export function subscribeThread(
  url: string,
  onEvent: (event: HargentEvent) => void,
  onStatus?: (status: "open" | "reconnecting") => void,
): () => void {
  const source = new EventSource(url, { withCredentials: true });
  source.onopen = () => onStatus?.("open");
  source.onerror = () => onStatus?.("reconnecting");
  source.onmessage = (e: MessageEvent<string>) => onEvent(JSON.parse(e.data) as HargentEvent);
  return () => source.close();
}
