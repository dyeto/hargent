import { describe, expect, it } from "vitest";
import { toThreadMessages } from "./runtime";
import { emptyState, fromHistory, pendingFor, reduce } from "./store";
import type { HargentEvent, Thread } from "./types";

let seq = 0;
const ev = (type: string, data: Record<string, unknown>, sub = 0): HargentEvent => ({
  id: `${type}-${seq}`, seq: sub ? seq : ++seq, sub, thread_id: "t", run_id: "r", type, ns: [], data, ts: "",
});
const thread = { id: "t", title: "New conversation", status: "idle" } as Thread;

describe("thread store", () => {
  it("streams a message then completes it", () => {
    let s = fromHistory(thread, [], []);
    s = reduce(s, ev("run.started", {}));
    s = reduce(s, ev("message.started", { message_id: "m1" }));
    s = reduce(s, ev("message.delta", { message_id: "m1", delta: "Hel" }, 1));
    s = reduce(s, ev("message.delta", { message_id: "m1", delta: "lo" }, 2));
    expect(s.messages.m1?.text).toBe("Hello");
    s = reduce(s, ev("message.completed", { message: { id: "m1", role: "assistant", content: "Hello!" } }));
    s = reduce(s, ev("message.delta", { message_id: "m1", delta: "late" }, 1));
    expect(s.messages.m1).toMatchObject({ text: "Hello!", status: "complete" });
    s = reduce(s, ev("run.completed", {}));
    expect(s.running).toBe(false);
    expect(s.order).toEqual(["m1"]);
  });

  it("tracks tool calls, approvals and results", () => {
    let s = reduce(emptyState, ev("message.completed", {
      message: { id: "a1", role: "assistant", content: "", tool_calls: [{ id: "c1", name: "x", args: {} }] },
    }));
    expect(s.tools.c1?.status).toBe("pending");
    s = reduce(s, ev("inbox.created", { item_id: "i1", tool_call_id: "c1", kind: "tool_approval" }));
    expect(pendingFor(s, "c1")?.item_id).toBe("i1");
    s = reduce(s, ev("inbox.resolved", { item_id: "i1" }));
    expect(pendingFor(s, "c1")).toBeUndefined();
    s = reduce(s, ev("tool.started", { tool_call_id: "c1" }));
    s = reduce(s, ev("tool.failed", {
      tool_call_id: "c1", message: { id: "t1", role: "tool", content: "boom", tool_call_id: "c1", status: "error" },
    }));
    expect(s.tools.c1).toEqual({ status: "error", result: "boom" });
    expect(s.order).toEqual(["a1"]);
  });

  it("updates the thread title", () => {
    const s = reduce(fromHistory(thread, [], []), ev("thread.updated", { title: "Hi" }));
    expect(s.thread?.title).toBe("Hi");
  });

  it("follows the thread status from run events", () => {
    let s = fromHistory(thread, [], []);
    s = reduce(s, ev("run.started", {}));
    expect(s.thread?.status).toBe("busy");
    s = reduce(s, ev("run.interrupted", {}));
    expect(s.thread?.status).toBe("interrupted");
    s = reduce(s, ev("run.completed", {}));
    expect(s.thread?.status).toBe("idle");
  });

  it("keeps the last turn running until the run ends, also while a tool runs", () => {
    let s = fromHistory(thread, [], []);
    s = reduce(s, ev("run.started", {}));
    s = reduce(s, ev("message.completed", {
      message: { id: "a1", role: "assistant", content: "", tool_calls: [{ id: "c1", name: "x", args: {} }] },
    }));
    const status = () => toThreadMessages(s).at(-1)?.status?.type;
    expect(status()).toBe("running");
    s = reduce(s, ev("tool.completed", {
      tool_call_id: "c1", message: { id: "t1", role: "tool", content: "ok", tool_call_id: "c1" },
    }));
    expect(status()).toBe("running");
    s = reduce(s, ev("message.completed", { message: { id: "a2", role: "assistant", content: "Done" } }));
    expect(status()).toBe("running");
    s = reduce(s, ev("run.completed", {}));
    expect(status()).toBe("complete");
  });

  it("merges a model turn and truncates on regenerate", () => {
    let s = fromHistory(thread, [
      { id: "u1", role: "user", content: "hi" },
      { id: "a1", role: "assistant", content: "", tool_calls: [{ id: "c1", name: "t", args: {} }] },
      { id: "t1", role: "tool", content: "ok", tool_call_id: "c1" },
      { id: "a2", role: "assistant", content: "done" },
    ], []);
    const turns = toThreadMessages(s);
    expect(turns.map((m: { role: string }) => m.role)).toEqual(["user", "assistant"]);
    expect((turns[1]?.metadata?.custom as { messageId: string }).messageId).toBe("a2");
    s = reduce(s, ev("run.created", { regenerate: { message_id: "u1" } }));
    expect(s.order).toEqual(["u1"]);
  });

  it("sums the usage of a turn's model calls", () => {
    const s = fromHistory(thread, [
      { id: "u1", role: "user", content: "hi" },
      {
        id: "a1", role: "assistant", content: "", tool_calls: [{ id: "c1", name: "t", args: {} }],
        usage: { model: "p:a", input_tokens: 10, output_tokens: 2, cost: 0.001 },
      },
      { id: "t1", role: "tool", content: "ok", tool_call_id: "c1" },
      { id: "a2", role: "assistant", content: "done", usage: { model: "p:a", input_tokens: 20, output_tokens: 3, cost: 0.002 } },
      { id: "u2", role: "user", content: "again" },
      { id: "a3", role: "assistant", content: "x", usage: { model: "p:a", input_tokens: 1, output_tokens: 1, cost: 0.001 } },
      { id: "a4", role: "assistant", content: "y", usage: { model: "p:b", input_tokens: 1, output_tokens: 1, cost: null } },
    ], []);
    const usage = (i: number) => (toThreadMessages(s)[i]?.metadata?.custom as { usage?: Record<string, unknown> }).usage;
    expect(usage(1)).toMatchObject({ models: ["p:a"], input_tokens: 30, output_tokens: 5 });
    expect(usage(1)?.cost).toBeCloseTo(0.003);
    expect(usage(3)).toMatchObject({ models: ["p:a", "p:b"], cost: null });
  });

  it("measures reasoning time", () => {
    let s = reduce(fromHistory(thread, [], []), ev("message.started", { message_id: "a" }));
    s = reduce(s, { ...ev("reasoning.delta", { message_id: "a", delta: "hm" }), ts: "2026-01-01T00:00:00Z" });
    s = reduce(s, { ...ev("message.delta", { message_id: "a", delta: "x" }), ts: "2026-01-01T00:00:03Z" });
    expect(s.messages.a?.reasoningMs).toBe(3000);
  });
});
