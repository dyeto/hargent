"""Interrupts → inbox items → resume.

Interrupt shapes handled:
- batch approval (`HumanInTheLoopMiddleware`, deepagents `interrupt_on`): `{action_requests, review_configs}`,
  one item per action, resumed with `{"decisions": [...]}` in action order;
- per-call approval: `{type: "tool_approval", tool_call_id, name, args, ...}`, resumed with one decision;
- `{kind: "mcp_auth", server, title, auth_type, help_url}` (an MCP tool whose user has not connected
  to its per-user server): one `mcp_auth` item, resumed with "connected" once they have;
- `{kind: "question", question, options}` (the `ask_user` tool) and anything else (e.g. a question from
  `interrupt(...)` in a graph): one `question` item, resumed with the `value` of the answer.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import timedelta
from typing import Any

from langgraph.types import Interrupt
from pydantic import BaseModel

from hargent.domain.errors import Conflict, HargentError, NotFound
from hargent.domain.ids import utcnow
from hargent.domain.models import InboxItem, Principal, Run
from hargent.domain.policy import QueryFilter
from hargent.events.log import EventLog
from hargent.interfaces.repositories import Repositories

ALL_DECISIONS = ["approve", "edit", "reject", "respond"]


class Answer(BaseModel):
    """Answer to one inbox item.

    Tool approvals: `type` in allowed_decisions; `args` for edit; `message` for reject/respond;
    `allow_thread` with approve: the tool runs without asking for the rest of the thread.
    Questions: `value`.
    """

    type: str = "respond"
    args: dict[str, Any] | None = None
    message: str | None = None
    value: Any = None
    allow_thread: bool = False


EXPIRED_APPROVAL = "The approval request expired before anyone answered."
EXPIRED_QUESTION = "(No answer: the question expired.)"


class InboxService:
    """`expiry_s`: pending items expire after this many seconds (0: never)."""

    def __init__(self, repos: Repositories, events: EventLog, expiry_s: float = 0) -> None:
        self.repos = repos
        self.events = events
        self.expiry_s = expiry_s

    # --- creation ------------------------------------------------------------------------------

    async def create_items(
        self,
        run: Run,
        interrupts: list[Interrupt],
        tool_calls: list[dict[str, Any]],
        allowed: Callable[[str], bool] = lambda _tool: False,
    ) -> list[InboxItem]:
        """Items for the run's interrupts. Approvals of tools `allowed` for the thread are recorded as
        approved, without asking."""
        unused = list(tool_calls)
        rows: list[dict[str, Any]] = []
        for intr in interrupts:
            rows.extend(self._items_for(run, intr, unused))
        for row in rows:
            if row["kind"] == "tool_approval" and allowed(row["payload"]["action"]["name"]):
                row.update(status="resolved", response={"type": "approve"}, responded_by=None)
        if self.expiry_s:
            expires_at = utcnow() + timedelta(seconds=self.expiry_s)
            for row in rows:
                row["expires_at"] = expires_at
                row["payload"] = {**row["payload"], "expires_at": expires_at.isoformat()}
        async with self.repos.transaction():
            items = await self.repos.inbox.create_many(rows)
        for item in items:
            if item.status != "pending":
                continue
            await self.events.append(
                run.thread_id, "inbox.created", {"item_id": item.id, **item.payload}, run_id=run.id
            )
        return items

    def _items_for(self, run: Run, intr: Interrupt, unused: list[dict[str, Any]]) -> list[dict[str, Any]]:
        value = intr.value
        base = {"thread_id": run.thread_id, "run_id": run.id, "interrupt_id": intr.id}
        if isinstance(value, dict) and "action_requests" in value:
            configs = {c["action_name"]: c for c in value.get("review_configs", [])}
            out = []
            for i, action in enumerate(value["action_requests"]):
                allowed = configs.get(action["name"], {}).get("allowed_decisions", ALL_DECISIONS)
                call = _take_tool_call(unused, action["name"], action.get("args", {}))
                out.append(
                    {
                        **base,
                        "action_index": i,
                        "kind": "tool_approval",
                        "allowed_decisions": allowed,
                        "payload": _approval_payload(intr.id, i, action, allowed, call),
                    }
                )
            return out
        if isinstance(value, dict) and value.get("type") == "tool_approval":
            allowed = ALL_DECISIONS
            action = {
                "name": value["name"],
                "args": value.get("args", {}),
                "description": value.get("description"),
            }
            call = {"id": value.get("tool_call_id")}
            return [
                {
                    **base,
                    "action_index": 0,
                    "kind": "tool_approval",
                    "allowed_decisions": allowed,
                    "payload": {**_approval_payload(intr.id, 0, action, allowed, call), "mode": "per_call"},
                }
            ]
        if isinstance(value, dict) and value.get("kind") == "mcp_auth":
            payload = {
                "interrupt_id": intr.id,
                "action_index": 0,
                "kind": "mcp_auth",
                "reason": "mcp_auth",
                "message": f"Connect your {value['title']} account to continue.",
                "server": value["server"],
                "title": value["title"],
                "auth_type": value["auth_type"],
                "help_url": value.get("help_url") or "",
                "allowed_decisions": ["respond"],
                "expires_at": None,
                "metadata": {},
            }
            return [
                {
                    **base,
                    "action_index": 0,
                    "kind": "mcp_auth",
                    "allowed_decisions": ["respond"],
                    "payload": payload,
                }
            ]
        asked = isinstance(value, dict) and value.get("kind") == "question"
        payload = {
            "interrupt_id": intr.id,
            "action_index": 0,
            "kind": "question",
            "reason": "question",
            "message": value.get("question") if asked else value if isinstance(value, str) else None,
            "options": list(value.get("options") or []) if asked else [],
            "value": value,
            "allowed_decisions": ["respond"],
            "expires_at": None,
            "metadata": {},
        }
        return [
            {
                **base,
                "action_index": 0,
                "kind": "question",
                "allowed_decisions": ["respond"],
                "payload": payload,
            }
        ]

    # --- answers -------------------------------------------------------------------------------

    async def answer(
        self, principal: Principal, thread_id: str, answers: dict[str, Answer]
    ) -> dict[str, Any] | None:
        """Resolve items. Returns the resume map when every item of the run is answered."""
        if not answers:
            raise HargentError("No answers given", code="empty_answer")
        run_id: str | None = None
        async with self.repos.transaction():
            resolved: list[InboxItem] = []
            for item_id, answer in answers.items():
                item = await self.repos.inbox.get(item_id)
                if item is None or item.thread_id != thread_id:
                    raise NotFound(f"Inbox item {item_id} not found", code="inbox_item_not_found")
                if item.status != "pending":
                    raise Conflict(f"Inbox item {item_id} is {item.status}", code="inbox_item_not_pending")
                if run_id is not None and item.run_id != run_id:
                    raise HargentError("Answers must belong to one run", code="mixed_runs")
                run_id = item.run_id
                response = _validate(item, answer)
                await self.repos.inbox.update(
                    item.id, status="resolved", response=response, responded_by=principal.id
                )
                resolved.append(item)
            items = await self.repos.inbox.list_for_run(run_id)
        for item in resolved:
            await self.events.append(
                thread_id,
                "inbox.resolved",
                {"item_id": item.id, "interrupt_id": item.interrupt_id, "action_index": item.action_index},
                run_id=item.run_id,
            )
        if any(i.status == "pending" for i in items):
            return None
        return {"run_id": run_id, "resume": resume_map(items)}

    async def expire_due(self) -> list[dict[str, Any]]:
        """Expire pending items past their `expires_at`: approvals are rejected, questions get no answer.
        Returns `{thread_id, run_id, resume}` for each run whose items are now all settled."""
        async with self.repos.transaction():
            expired = []
            for item in await self.repos.inbox.list_expired(utcnow()):
                # Conditional: with several workers, each item expires once, in one process.
                if await self.repos.inbox.settle(item.id, "expired", response=_expired_response(item)):
                    expired.append(item)
            runs = {item.run_id: item.thread_id for item in expired}
            settled = []
            for run_id, thread_id in runs.items():
                items = await self.repos.inbox.list_for_run(run_id)
                if not any(i.status == "pending" for i in items):
                    settled.append({"thread_id": thread_id, "run_id": run_id, "resume": resume_map(items)})
        for item in expired:
            await self.events.append(
                item.thread_id,
                "inbox.expired",
                {"item_id": item.id, "interrupt_id": item.interrupt_id, "action_index": item.action_index},
                run_id=item.run_id,
            )
        return settled

    async def cancel_pending(self, principal: Principal, thread_id: str) -> list[InboxItem]:
        async with self.repos.transaction():
            pending = await self.repos.inbox.list_pending(_owner_filter(principal), thread_id=thread_id)
            for item in pending:
                await self.repos.inbox.update(item.id, status="cancelled", responded_by=principal.id)
        for item in pending:
            await self.events.append(
                thread_id, "inbox.resolved", {"item_id": item.id, "status": "cancelled"}, run_id=item.run_id
            )
        return pending


def _expired_response(item: InboxItem) -> dict[str, Any]:
    if item.kind == "tool_approval":
        return {"type": "reject", "message": EXPIRED_APPROVAL}
    return {"type": "respond", "value": EXPIRED_QUESTION}


def _owner_filter(principal: Principal) -> QueryFilter:
    return QueryFilter(owner_id=None if principal.is_admin else principal.id)


def _take_tool_call(unused: list[dict[str, Any]], name: str, args: dict[str, Any]) -> dict[str, Any]:
    for i, call in enumerate(unused):
        if call.get("name") == name and call.get("args") == args:
            return unused.pop(i)
    for i, call in enumerate(unused):
        if call.get("name") == name:
            return unused.pop(i)
    return {}


def _approval_payload(
    interrupt_id: str, index: int, action: dict[str, Any], allowed: list[str], call: dict[str, Any]
) -> dict[str, Any]:
    server, _, tool = action["name"].partition("__")
    return {
        "interrupt_id": interrupt_id,
        "action_index": index,
        "kind": "tool_approval",
        "reason": "tool_call",
        "message": action.get("description") or f"Run {action['name']}?",
        "tool_call_id": call.get("id"),
        "action": {"name": action["name"], "args": action.get("args", {})},
        "allowed_decisions": allowed,
        "expires_at": None,
        "metadata": {"server": server, "tool": tool} if tool else {},
    }


def _validate(item: InboxItem, answer: Answer) -> dict[str, Any]:
    if item.kind != "tool_approval":
        return {"type": "respond", "value": answer.value if answer.value is not None else answer.message}
    if answer.type not in item.allowed_decisions:
        raise HargentError(
            f"Decision '{answer.type}' is not allowed",
            code="decision_not_allowed",
            details={"allowed": item.allowed_decisions},
        )
    action = item.payload["action"]
    if answer.type == "approve":
        return {"type": "approve"}
    if answer.type == "edit":
        if answer.args is None:
            raise HargentError("An edit needs `args`", code="invalid_decision")
        return {"type": "edit", "edited_action": {"name": action["name"], "args": answer.args}}
    if answer.type == "reject":
        return {"type": "reject", **({"message": answer.message} if answer.message else {})}
    if not answer.message:
        raise HargentError("A respond decision needs `message`", code="invalid_decision")
    return {"type": "respond", "message": answer.message}


def resume_map(items: list[InboxItem]) -> dict[str, Any]:
    """Interrupt id → resume value, from resolved items (cancelled items reject)."""
    by_interrupt: dict[str, list[InboxItem]] = {}
    for item in items:
        by_interrupt.setdefault(item.interrupt_id, []).append(item)
    resume: dict[str, Any] = {}
    for interrupt_id, group in by_interrupt.items():
        group.sort(key=lambda i: i.action_index)
        first = group[0]
        if first.kind in ("question", "mcp_auth"):
            resume[interrupt_id] = (first.response or {}).get("value")
        elif first.payload.get("mode") == "per_call":
            resume[interrupt_id] = first.response or {"type": "reject"}
        else:
            resume[interrupt_id] = {"decisions": [i.response or {"type": "reject"} for i in group]}
    return resume
