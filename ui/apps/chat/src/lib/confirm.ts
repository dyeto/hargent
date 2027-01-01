/** Confirmations shown in the app's own dialog (`ConfirmDialog`), one at a time. */

export type ConfirmRequest = {
  title: string;
  message?: string;
  /** Label of the red button, named for the action ("Delete", "Uninstall"). */
  action: string;
};

type Pending = ConfirmRequest & { resolve: (ok: boolean) => void };

let queue: Pending[] = [];
const listeners = new Set<(current: ConfirmRequest | null) => void>();

function notify() {
  const current = queue[0] ?? null;
  listeners.forEach((listener) => listener(current));
}

/** Resolves true when the user confirms, false when they cancel. */
export function confirmAction(request: ConfirmRequest): Promise<boolean> {
  return new Promise((resolve) => {
    queue = [...queue, { ...request, resolve }];
    if (queue.length === 1) notify();
  });
}

/** Answer the confirmation shown; the next one, if any, is shown. */
export function answerConfirm(ok: boolean) {
  const [current, ...rest] = queue;
  if (!current) return;
  queue = rest;
  current.resolve(ok);
  notify();
}

/** Follow the confirmation to show (null: none). Returns the function that stops following. */
export function onConfirm(listener: (current: ConfirmRequest | null) => void): () => void {
  listeners.add(listener);
  listener(queue[0] ?? null);
  return () => {
    listeners.delete(listener);
  };
}
