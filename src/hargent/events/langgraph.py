"""Translate a LangGraph stream into Hargent events.

Consumes `graph.astream(..., stream_mode=STREAM_MODES, subgraphs=True)` output.
"""

from __future__ import annotations

import json
import time
from typing import Any

from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langgraph.types import Interrupt

from hargent.domain.usage import Usage, UsageView
from hargent.events.log import EventLog
from hargent.events.messages import reasoning_of, serialize_message, text_of

STREAM_MODES = ["messages", "updates", "tasks", "custom"]
DELTA_FLUSH_S = 0.05


def _ns(raw: tuple[str, ...]) -> list[str]:
    return [part.split(":", 1)[0] for part in raw]


TASK_TOOL = "task"  # the tool that runs a subagent
# State keys with their own events (or none); any other key changed by a node goes out as `state.updated`.
OWN_EVENTS = {"messages", "todos", "files", "jump_to", "structured_response"}


class LangGraphTranslator:
    """`model`: the run's model, for responses that do not say which model made them. `view`: what users
    see of each answer's usage."""

    def __init__(
        self, log: EventLog, thread_id: str, run_id: str, model: str = "", view: UsageView | None = None
    ) -> None:
        self.log = log
        self.thread_id = thread_id
        self.run_id = run_id
        self.last_seq = 0
        self._sub = 0
        self._started: set[str] = set()
        self._completed: dict[str, str] = {}
        self._tools_started: set[str] = set()
        # Text and reasoning streamed so far per top-level message, until the full message arrives.
        self._streamed: dict[str, dict[str, str]] = {}
        self._pending: dict[tuple[str, str, str], dict[str, Any]] = {}
        self._last_flush = time.monotonic()
        self.interrupts: dict[str, Interrupt] = {}
        self.model = model
        self.view = view
        self.usage: dict[str, Usage] = {}  # per model ref
        # Subagent runs: graph task id of the `task` tool call → (tool call id, subagent name).
        self._subagents: dict[str, tuple[str, str]] = {}
        # Tool calls a subagent's model made that have no result yet (approvals inside subagents).
        self.subagent_tool_calls: dict[str, dict[str, Any]] = {}

    async def emit(self, type: str, data: dict[str, Any], ns: list[str] | None = None) -> None:
        await self.flush()
        event = await self.log.append(self.thread_id, type, data, run_id=self.run_id, ns=ns)
        self.last_seq = event.seq
        self._sub = 0

    async def flush(self) -> None:
        pending, self._pending = self._pending, {}
        for (type, _, _), data in pending.items():
            self._sub += 1
            await self.log.delta(
                self.thread_id,
                self.run_id,
                type,
                data["data"],
                seq=self.last_seq,
                sub=self._sub,
                ns=data["ns"],
            )
        self._last_flush = time.monotonic()

    async def feed(self, chunk: tuple[tuple[str, ...], str, Any]) -> None:
        raw_ns, mode, data = chunk
        ns = self._namespace(raw_ns)
        if mode == "messages":
            await self._on_message_chunk(data[0], ns)
        elif mode == "updates":
            await self._on_updates(data, ns)
        elif mode == "tasks":
            await self._on_task(data, ns)
        elif mode == "custom":
            name = data.get("name", "event") if isinstance(data, dict) else "event"
            await self.emit(f"custom.{name}", data if isinstance(data, dict) else {"value": data}, ns)
        if self._pending and time.monotonic() - self._last_flush >= DELTA_FLUSH_S:
            await self.flush()

    def _namespace(self, raw: tuple[str, ...]) -> list[str]:
        """Event `ns`: inside a subagent, the id of its `task` tool call first (two runs of one subagent
        stay apart); else the graph path."""
        if raw:
            node, _, task_id = raw[0].partition(":")
            if node == "tools" and task_id in self._subagents:
                return [self._subagents[task_id][0], *_ns(raw[1:])]
        return _ns(raw)

    async def _on_message_chunk(self, message: Any, ns: list[str]) -> None:
        if not isinstance(message, AIMessage | AIMessageChunk) or not message.id:
            return
        if message.id not in self._started:
            self._started.add(message.id)
            await self.emit("message.started", {"message_id": message.id, "role": "assistant"}, ns)
        text, reasoning = text_of(message.content), reasoning_of(message)
        if not ns and (text or reasoning):
            streamed = self._streamed.setdefault(message.id, {"text": "", "reasoning": ""})
            streamed["text"] += text
            streamed["reasoning"] += reasoning
        if text:
            self._append_delta("message.delta", message.id, "", {"message_id": message.id, "delta": text}, ns)
        if reasoning:
            self._append_delta(
                "reasoning.delta", message.id, "", {"message_id": message.id, "delta": reasoning}, ns
            )
        for tc in getattr(message, "tool_call_chunks", None) or []:
            if tc.get("args"):
                key = str(tc.get("index") if tc.get("index") is not None else tc.get("id"))
                payload = {
                    "message_id": message.id,
                    "index": tc.get("index"),
                    "tool_call_id": tc.get("id"),
                    "name": tc.get("name"),
                    "delta": tc["args"],
                }
                self._append_delta("tool.args.delta", message.id, key, payload, ns)

    def _append_delta(
        self, type: str, message_id: str, key: str, data: dict[str, Any], ns: list[str]
    ) -> None:
        slot = self._pending.get((type, message_id, key))
        if slot is None:
            self._pending[(type, message_id, key)] = {"data": data, "ns": ns}
        else:
            slot["data"]["delta"] += data["delta"]

    async def _on_updates(self, data: dict[str, Any], ns: list[str]) -> None:
        for node, update in data.items():
            if node == "__interrupt__":
                for intr in update:
                    self.interrupts[intr.id] = intr
                continue
            if not isinstance(update, dict):
                continue
            for message in update.get("messages") or []:
                if isinstance(message, AIMessage):
                    await self._on_ai_message(message, ns)
                elif isinstance(message, ToolMessage):
                    await self._on_tool_message(message, ns, update.get("files"))
            if "todos" in update:
                await self.emit("state.todos", {"todos": update["todos"]}, ns)
            if update.get("files"):
                await self.emit("state.files", {"files": _file_changes(update["files"])}, ns)
            patch = [
                {"op": "replace", "path": f"/{key}", "value": _plain(value)}
                for key, value in update.items()
                if key not in OWN_EVENTS and not key.startswith("_")
            ]
            if patch:
                await self.emit("state.updated", {"patch": patch}, ns)

    async def _on_ai_message(self, message: AIMessage, ns: list[str]) -> None:
        if ns:
            for call in message.tool_calls:
                if call.get("id"):
                    self.subagent_tool_calls[call["id"]] = dict(call)
        serialized = serialize_message(message)
        fingerprint = json.dumps(serialized, sort_keys=True, default=str)
        if self._completed.get(message.id) == fingerprint:
            return
        first_time = message.id not in self._completed
        self._completed[message.id] = fingerprint
        usage = Usage.of(message, self.model)
        if usage is not None:
            serialized["usage"] = usage.model_dump()
        if first_time and message.id in self._started and usage is not None:
            self.usage.setdefault(usage.model, Usage(model=usage.model)).add(usage)
            await self.emit("usage.updated", self.totals(), ns)
        if self.view is not None:
            serialized = self.view.apply(serialized)
        await self.emit("message.completed", {"message": serialized}, ns)

    def unfinished(self) -> list[AIMessage]:
        """Top-level messages cut off mid-stream (the run was stopped), as far as they got."""
        out = []
        for message_id, streamed in self._streamed.items():
            if message_id in self._completed:
                continue
            extra = {"reasoning_content": streamed["reasoning"]} if streamed["reasoning"] else {}
            out.append(AIMessage(id=message_id, content=streamed["text"], additional_kwargs=extra))
        return out

    async def complete(self, message: AIMessage) -> None:
        """Announce a message the graph did not finish (a stopped run's partial answer)."""
        await self._on_ai_message(message, [])

    def totals(self) -> dict[str, int]:
        """Token counts of the run so far, over all models."""
        total = Usage(model="")
        for usage in self.usage.values():
            total.add(usage)
        return {**total.tokens(), "total_tokens": total.input_tokens + total.output_tokens}

    async def _on_tool_message(
        self, message: ToolMessage, ns: list[str], files: dict[str, Any] | None = None
    ) -> None:
        payload = {
            "tool_call_id": message.tool_call_id,
            "name": message.name,
            "message": serialize_message(message, files),
        }
        self.subagent_tool_calls.pop(message.tool_call_id, None)
        failed = message.status == "error"
        await self.emit("tool.failed" if failed else "tool.completed", payload, ns)
        for task_id, (call_id, name) in list(self._subagents.items()):
            if call_id == message.tool_call_id:
                del self._subagents[task_id]
                data = {"tool_call_id": call_id, "name": name}
                await self.emit("subagent.failed" if failed else "subagent.completed", data, ns)

    async def _on_task(self, data: dict[str, Any], ns: list[str]) -> None:
        if data.get("name") != "tools" or "result" in data:
            return
        for call in _tool_calls_in(data.get("input")):
            if call.get("id") and call["id"] not in self._tools_started:
                self._tools_started.add(call["id"])
                args = call.get("args", {})
                await self.emit(
                    "tool.started", {"tool_call_id": call["id"], "name": call.get("name"), "args": args}, ns
                )
                if call.get("name") == TASK_TOOL and data.get("id"):
                    name = str(args.get("subagent_type", ""))
                    self._subagents[data["id"]] = (call["id"], name)
                    await self.emit(
                        "subagent.started",
                        {
                            "tool_call_id": call["id"],
                            "name": name,
                            "description": args.get("description", ""),
                        },
                        ns,
                    )


def _file_changes(files: dict[str, Any]) -> dict[str, dict[str, Any] | None]:
    """Changed files: path → `{size}` (characters), or None when deleted."""
    out: dict[str, dict[str, Any] | None] = {}
    for path, data in files.items():
        if data is None:
            out[path] = None
        else:
            content = data.get("content", "") if isinstance(data, dict) else data
            text = "\n".join(content) if isinstance(content, list) else str(content)
            out[path] = {"size": len(text)}
    return out


def _plain(value: Any) -> Any:
    """A JSON value for the event log (objects it cannot encode become strings)."""
    return json.loads(json.dumps(value, default=str))


def _tool_calls_in(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [c for v in value for c in _tool_calls_in(v)]
    if isinstance(value, dict):
        if "tool_call" in value:
            return _tool_calls_in(value["tool_call"])
        if "name" in value and "id" in value:
            return [value]
    return []
