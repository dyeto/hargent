import { describe, expect, it } from "vitest";
import { answerConfirm, confirmAction, onConfirm, type ConfirmRequest } from "./confirm";

describe("confirmAction", () => {
  it("resolves with the user's answer, one confirmation at a time", async () => {
    const shown: (string | null)[] = [];
    const stop = onConfirm((c: ConfirmRequest | null) => shown.push(c?.title ?? null));

    const first = confirmAction({ title: "Delete agent 'a'?", action: "Delete" });
    const second = confirmAction({ title: "Uninstall 'p'?", action: "Uninstall" });
    expect(shown).toEqual([null, "Delete agent 'a'?"]);

    answerConfirm(true);
    expect(await first).toBe(true);
    expect(shown.at(-1)).toBe("Uninstall 'p'?");

    answerConfirm(false);
    expect(await second).toBe(false);
    expect(shown.at(-1)).toBe(null);
    stop();
  });

  it("ignores an answer when nothing is asked", () => {
    expect(() => answerConfirm(true)).not.toThrow();
  });
});
