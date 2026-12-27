import { useEffect, useRef } from "react";

export const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);
/** Shortcut hints as each platform writes them: ⇧⌘O and ⌘K on Apple devices, Ctrl+Shift+O and Ctrl+K elsewhere. */
export const HINTS = {
  "new-chat": isMac ? "⇧⌘O" : "Ctrl+Shift+O",
  search: isMac ? "⌘K" : "Ctrl+K",
};

export type Shortcut = "new-chat" | "search" | "focus-message" | "stop";

/** Which shortcut a key press is: ⌘/Ctrl+Shift+O new chat, ⌘/Ctrl+K search chats, Shift+Esc focus the
 * message box, Esc stop the run. */
export function shortcutOf(e: KeyboardEvent): Shortcut | null {
  const mod = isMac ? e.metaKey && !e.ctrlKey : e.ctrlKey && !e.metaKey;
  if (mod && e.shiftKey && !e.altKey && e.key.toLowerCase() === "o") return "new-chat";
  if (mod && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") return "search";
  if (e.key === "Escape" && e.shiftKey && !mod) return "focus-message";
  if (e.key === "Escape" && !e.shiftKey && !mod && !e.altKey) return "stop";
  return null;
}

/** Calls `handlers[shortcut]` on matching key presses anywhere in the page. */
export function useShortcuts(handlers: Partial<Record<Shortcut, () => void>>) {
  const ref = useRef(handlers);
  ref.current = handlers;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      const shortcut = shortcutOf(e);
      const handler = shortcut && ref.current[shortcut];
      if (!handler) return;
      e.preventDefault();
      handler();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}

/** Focus the message box (after the current render). */
export function focusMessageBox() {
  setTimeout(() => document.querySelector<HTMLTextAreaElement>('textarea[aria-label="Message"]')?.focus(), 0);
}
