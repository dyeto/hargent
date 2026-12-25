"""Run lifecycle: create, resume, cancel (RunService) and execute (RunRunner) (ARCHITECTURE 8)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from langchain_core.messages import AIMessage
from langgraph.types import Command

from hargent.domain.context import RunContext
from hargent.domain.errors import Conflict, Forbidden, NotFound
from hargent.domain.ids import new_id, utcnow
from hargent.domain.models import Principal, Run, Thread
from hargent.domain.policy import ResourceRef
from hargent.events.langgraph import STREAM_MODES, LangGraphTranslator
from hargent.events.log import EventLog
from hargent.inbox.service import Answer, InboxService
from hargent.interfaces.executor import Executor, RunJob
from hargent.interfaces.policy_provider import PolicyProvider
from hargent.interfaces.repositories import ActiveRunExists, Repositories
from hargent.runtime.registry import AgentRegistry

log = logging.getLogger(__name__)

DEFAULT_TITLE = "New conversation"
TITLE_LENGTH = 60
RECURSION_LIMIT = 200


class RunService:
    def __init__(
        self,
        repos: Repositories,
        events: EventLog,
        inbox: InboxService,
        agents: AgentRegistry,
        policy: PolicyProvider,
        default_model: str,
    ) -> None:
        self.repos = repos
        self.events = events
        self.inbox = inbox
        self.agents = agents
        self.policy = policy
        self.default_model = default_model
        self.executor: Executor | None = None

    # --- access ----------------------------------------------------------------------------

    async def thread_for(self, principal: Principal, thread_id: str, action: str = "read") -> Thread:
        thread = await self.repos.threads.get(thread_id)
        if thread is None:
            raise NotFound("Thread not found", code="thread_not_found")
        decision = await self.policy.check(
            principal, action, ResourceRef(type="thread", id=thread.id, owner_id=thread.owner_id)
        )
        if not decision.allowed:
            raise NotFound("Thread not found", code="thread_not_found")  # do not reveal existence
        return thread

    async def run_for(self, principal: Principal, run_id: str) -> Run:
        run = await self.repos.runs.get(run_id)
        if run is None:
            raise NotFound("Run not found", code="run_not_found")
        await self.thread_for(principal, run.thread_id)
        return run

    # --- threads ---------------------------------------------------------------------------

    async def create_thread(self, principal: Principal, agent_name: str, title: str | None = None) -> Thread:
        agent = self.agents.get(agent_name)
        decision = await self.policy.check(principal, "use", ResourceRef(type="agent", id=agent.name))
        if not decision.allowed:
            raise Forbidden("You cannot use this agent", code="agent_forbidden")
        return await self.repos.threads.create(
            agent_id=agent.name,
            agent_version=agent.version,
            owner_id=principal.id,
            title=title or DEFAULT_TITLE,
        )

    async def upgrade_thread(self, principal: Principal, thread_id: str) -> Thread:
        thread = await self.thread_for(principal, thread_id, "update")
        agent = self.agents.get(thread.agent_id)
        if thread.status in ("busy", "interrupted"):
            raise Conflict("Finish or cancel the current run first", code="thread_busy")
        await self.repos.threads.update(thread.id, agent_version=agent.version)
        await self.events.append(thread.id, "thread.updated", {"agent_version": agent.version})
        return await self.thread_for(principal, thread_id)

    # --- runs ------------------------------------------------------------------------------

    async def start_run(
        self, principal: Principal, thread_id: str, text: str, client_capabilities: list[str] | None = None
    ) -> Run:
        thread = await self.thread_for(principal, thread_id, "update")
        if thread.status == "interrupted":
            raise Conflict("Answer or cancel the pending inbox items first", code="thread_interrupted")
        message = {"id": f"msg_{new_id()}", "role": "user", "content": text}
        run = await self._create_run(
            thread, input={"message": message, "client_capabilities": client_capabilities or []}
        )
        await self.events.append(thread.id, "message.completed", {"message": message}, run_id=run.id)
        await self._submit(run)
        return run

    async def answer_inbox(
        self, principal: Principal, thread_id: str, answers: dict[str, Answer]
    ) -> Run | None:
        thread = await self.thread_for(principal, thread_id, "update")
        result = await self.inbox.answer(principal, thread.id, answers)
        if result is None:
            return None
        run = await self._create_run(
            thread, resume=result["resume"], parent_run_id=result["run_id"], from_interrupted=True
        )
        await self._submit(run)
        return run

    async def cancel_inbox(self, principal: Principal, thread_id: str) -> None:
        thread = await self.thread_for(principal, thread_id, "update")
        await self.inbox.cancel_pending(principal, thread.id)
        if thread.status == "interrupted":
            await self.repos.threads.update(thread.id, status="idle")
            await self.events.append(thread.id, "thread.updated", {"status": "idle"})

    async def cancel_run(self, principal: Principal, run_id: str) -> Run:
        run = await self.run_for(principal, run_id)
        async with self.repos.transaction():
            cancelled_pending = await self.repos.runs.transition(
                run.id, ["pending"], "cancelled", ended_at=utcnow()
            )
            if cancelled_pending:
                await self.repos.threads.update(run.thread_id, status="idle")
        if cancelled_pending:
            await self.events.append(run.thread_id, "run.cancelled", {"reason": "user"}, run_id=run.id)
        elif run.status == "running" and self.executor is not None:
            await self.executor.cancel(run.id, "user")
        return await self.run_for(principal, run_id)

    async def _create_run(
        self,
        thread: Thread,
        *,
        input: dict[str, Any] | None = None,
        resume: dict[str, Any] | None = None,
        parent_run_id: str | None = None,
        from_interrupted: bool = False,
    ) -> Run:
        agent = self.agents.get(thread.agent_id)
        model = thread.model_override or agent.spec.model or self.default_model
        try:
            async with self.repos.transaction():
                locked = await self.repos.threads.get(thread.id, for_update=True)
                if locked is None:
                    raise NotFound("Thread not found", code="thread_not_found")
                if locked.status == "interrupted" and not from_interrupted:
                    raise Conflict(
                        "Answer or cancel the pending inbox items first", code="thread_interrupted"
                    )
                run = await self.repos.runs.create(
                    thread_id=thread.id,
                    agent_version=thread.agent_version,
                    model=model,
                    status="pending",
                    input=input,
                    resume=resume,
                    parent_run_id=parent_run_id,
                    source="user",
                )
                await self.repos.threads.update(thread.id, status="busy")
        except ActiveRunExists as exc:
            raise Conflict("The thread already has an active run", code="thread_busy") from exc
        await self.events.append(
            thread.id, "run.created", {"run_id": run.id, "parent_run_id": parent_run_id}, run_id=run.id
        )
        return run

    async def _submit(self, run: Run) -> None:
        assert self.executor is not None, "RunService.executor not set"
        await self.executor.submit(RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id))


class RunRunner:
    """Executes one run: graph stream → events; interrupts → inbox; final status."""

    def __init__(
        self, repos: Repositories, events: EventLog, inbox: InboxService, agents: AgentRegistry
    ) -> None:
        self.repos = repos
        self.events = events
        self.inbox = inbox
        self.agents = agents

    async def __call__(self, job: RunJob) -> None:
        if not await self.repos.runs.transition(job.run_id, ["pending"], "running", started_at=utcnow()):
            return  # cancelled before it started
        run = await self.repos.runs.get(job.run_id)
        thread = await self.repos.threads.get(job.thread_id)
        assert run is not None and thread is not None
        translator = LangGraphTranslator(self.events, thread.id, run.id)
        await translator.emit("run.started", {"run_id": run.id, "model": run.model})
        try:
            await self._execute(run, thread, translator)
        except asyncio.CancelledError:
            await translator.flush()
            await self._finish(run, thread, "cancelled", "run.cancelled", {"reason": "cancelled"}, translator)
            raise
        except Exception as exc:
            log.exception("Run %s failed", run.id)
            await translator.flush()
            await self._finish(
                run,
                thread,
                "failed",
                "run.failed",
                {"error": str(exc)[:2000]},
                translator,
                error=str(exc)[:2000],
            )

    async def _execute(self, run: Run, thread: Thread, translator: LangGraphTranslator) -> None:
        graph = await self.agents.graph(thread.agent_id, run.agent_version)
        owner = await self.repos.users.get(thread.owner_id)
        assert owner is not None
        capabilities = (run.input or {}).get("client_capabilities", [])
        ctx = RunContext(
            principal=owner.to_principal(),
            tenant_id=thread.tenant_id,
            thread_id=thread.id,
            run_id=run.id,
            agent=thread.agent_id,
            model=run.model or "",
            client_capabilities=frozenset(capabilities),
        )
        config = {
            "configurable": {"thread_id": thread.id},
            "recursion_limit": RECURSION_LIMIT,
            "metadata": {"run_id": run.id, "user_id": owner.id},
        }
        if run.resume:
            graph_input: Any = Command(resume=run.resume)
        else:
            graph_input = {"messages": [run.input["message"]]}
        async for chunk in graph.astream(
            graph_input, config, context=ctx, stream_mode=STREAM_MODES, subgraphs=True
        ):
            await translator.feed(chunk)
        await translator.flush()

        state = await graph.aget_state(config)
        interrupts = list(state.interrupts) or list(translator.interrupts.values())
        if interrupts:
            messages = state.values.get("messages", [])
            last_ai = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
            tool_calls = list(last_ai.tool_calls) if last_ai else []
            run_now = await self.repos.runs.get(run.id)
            assert run_now is not None
            await self.inbox.create_items(run_now, interrupts, tool_calls)
            await self._finish(
                run,
                thread,
                "interrupted",
                "run.interrupted",
                {"interrupt_ids": [i.id for i in interrupts]},
                translator,
            )
            return
        await self._finish(run, thread, "completed", "run.completed", {"usage": translator.usage}, translator)

    async def _finish(
        self,
        run: Run,
        thread: Thread,
        status: str,
        event: str,
        data: dict[str, Any],
        translator: LangGraphTranslator,
        error: str | None = None,
    ) -> None:
        thread_status = {"interrupted": "interrupted", "failed": "error"}.get(status, "idle")
        async with self.repos.transaction():
            changed = await self.repos.runs.transition(
                run.id, ["running"], status, ended_at=utcnow(), error=error, usage=translator.usage
            )
            if changed:
                await self.repos.threads.update(thread.id, status=thread_status)
        if not changed:
            return
        await translator.emit(event, data)
        if status == "completed" and thread.title == DEFAULT_TITLE and run.input:
            title = _title_from(run.input["message"]["content"])
            await self.repos.threads.update(thread.id, title=title)
            await self.events.append(thread.id, "thread.updated", {"title": title}, run_id=run.id)


def _title_from(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= TITLE_LENGTH else line[: TITLE_LENGTH - 1].rstrip() + "…"
