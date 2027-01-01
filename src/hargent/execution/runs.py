"""Run lifecycle: create, resume, cancel (RunService) and execute (RunRunner)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any
from uuid import uuid4

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage
from langgraph.errors import GraphRecursionError
from langgraph.types import Command

from hargent.domain.agent import AnyAgent
from hargent.domain.context import RunContext
from hargent.domain.errors import Conflict, Forbidden, HargentError, NotFound
from hargent.domain.ids import as_utc, new_id, utcnow
from hargent.domain.models import Principal, Run, Thread
from hargent.domain.policy import ResourceRef
from hargent.domain.skills import Skill, SkillRef
from hargent.domain.usage import PriceOf, UsageView
from hargent.events.langgraph import STREAM_MODES, LangGraphTranslator
from hargent.events.log import EventLog
from hargent.events.messages import text_of
from hargent.execution.approvals import ThreadApprovals
from hargent.inbox.service import Answer, InboxService, resume_map
from hargent.interfaces.executor import Executor, RunJob
from hargent.interfaces.model_provider import ModelProvider
from hargent.interfaces.policy_provider import PolicyProvider
from hargent.interfaces.repositories import ActiveRunExists, Repositories
from hargent.runtime.registry import AgentRegistry
from hargent.skills.library import SkillLibrary
from hargent.telemetry import capture, continued

log = logging.getLogger(__name__)

DEFAULT_TITLE = "New conversation"
TITLE_LENGTH = 60
TITLE_INPUT_CHARS = 1000
TITLE_TIMEOUT_S = 30
TITLE_PROMPT = (
    "Write a short title (at most 6 words) for a conversation that starts with the user's message below, "
    "in the language of that message. Reply with the title only, without quotes."
)


class RunService:
    def __init__(
        self,
        repos: Repositories,
        events: EventLog,
        inbox: InboxService,
        agents: AgentRegistry,
        policy: PolicyProvider,
        default_model: str,
        models: ModelProvider | None = None,
        approvals: ThreadApprovals | None = None,
    ) -> None:
        self.repos = repos
        self.models = models
        self.approvals = approvals or ThreadApprovals(lambda _name: None)
        self._background: set[asyncio.Task[None]] = set()
        self.events = events
        self.inbox = inbox
        self.agents = agents
        self.policy = policy
        self.default_model = default_model
        self.executor: Executor | None = None
        self.skills: SkillLibrary | None = None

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

    async def create_thread(
        self, principal: Principal, agent_name: str, title: str | None = None, model: str | None = None
    ) -> Thread:
        agent = self.agents.get(agent_name)
        if agent.name in self.agents.disabled:
            raise Forbidden("This agent is disabled", code="agent_disabled")
        await self.check_use(principal, agent.name)
        thread = await self.repos.threads.create(
            agent_id=agent.name,
            agent_version=agent.version,
            owner_id=principal.id,
            title=title or DEFAULT_TITLE,
            model_override=self.model_override(agent, model),
        )
        await self.events.to_owner(thread, "thread.created")
        return thread

    async def check_use(self, principal: Principal, agent_name: str) -> None:
        access = self.agents.access.get(agent_name, [])
        ref = ResourceRef(type="agent", id=agent_name, attrs={"access": access})
        if not (await self.policy.check(principal, "use", ref)).allowed:
            raise Forbidden("You cannot use this agent", code="agent_forbidden")

    def default_model_of(self, agent: AnyAgent) -> str:
        return agent.spec.model or self.default_model

    def model_override(self, agent: AnyAgent, model: str | None) -> str | None:
        """What a thread stores for the model a user picked: None for the agent's default model."""
        if model is None or model == self.default_model_of(agent):
            return None
        if model not in agent.spec.allowed_models:
            raise HargentError(
                f"Agent '{agent.name}' does not offer model '{model}'", code="model_not_allowed"
            )
        return model

    async def set_model(self, principal: Principal, thread_id: str, model: str | None) -> None:
        """The model of the thread's next runs (None: the agent's default)."""
        thread = await self.thread_for(principal, thread_id, "update")
        override = self.model_override(self.agents.get(thread.agent_id), model)
        await self.repos.threads.update(thread.id, model_override=override)
        await self.events.append(thread.id, "thread.updated", {"model_override": override})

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
        self,
        principal: Principal,
        thread_id: str,
        text: str,
        client_capabilities: list[str] | None = None,
        skills: list[str] | None = None,
        timezone: str | None = None,
    ) -> Run:
        """`skills`: skills the user chose with `/`. Each one not yet in the conversation the model sees
        is added before the message; the message lists them all. `timezone`: the user's, for the tools."""
        thread = await self.thread_for(principal, thread_id, "update")
        if thread.status == "interrupted":
            raise Conflict("Answer or cancel the pending inbox items first", code="thread_interrupted")
        await self.check_use(principal, thread.agent_id)
        chosen, added = await self._chosen_skills(thread, skills or [])
        message = user_message(text, chosen)
        run_input: dict[str, Any] = {
            "message": message,
            "skills": added,
            "client_capabilities": client_capabilities or [],
        }
        if timezone:
            run_input["timezone"] = timezone
        run = await self._create_run(thread, input=run_input)
        for skill in added:
            await self.events.append(thread.id, "message.completed", {"message": skill}, run_id=run.id)
        await self.events.append(thread.id, "message.completed", {"message": message}, run_id=run.id)
        await self._submit(run)
        if thread.title == DEFAULT_TITLE and self.models is not None:
            task = asyncio.create_task(self._generate_title(thread.id, text, run.model or self.default_model))
            self._background.add(task)
            task.add_done_callback(self._background.discard)
        return run

    async def choosable_skills(self, agent: AnyAgent) -> list[Skill]:
        """The agent's skills users can choose with `/`."""
        return self.skills.choosable(agent.spec.skills) if self.skills else []

    def check_skills(self, refs: list[SkillRef], names: list[str]) -> list[Skill]:
        """The skills `names`, when users can choose them among `refs` (an agent's skills)."""
        offered = {s.name: s for s in (self.skills.choosable(refs) if self.skills else [])}
        if unknown := [n for n in names if n not in offered]:
            raise HargentError(f"This agent has no skill {unknown} to choose", code="unknown_skill")
        return [offered[n] for n in dict.fromkeys(names)]

    async def _chosen_skills(
        self,
        thread: Thread,
        names: list[str],
        seen: list[AnyMessage] | None = None,
        *,
        known_only: bool = False,
    ) -> tuple[list[Skill], list[dict[str, Any]]]:
        """The skills chosen, and the messages adding those not in `seen` (default: the conversation the
        model sees now). `known_only`: skip names the agent no longer offers instead of refusing."""
        if not names or self.skills is None:
            return [], []
        version = await self.agents.version(thread.agent_id, thread.agent_version)
        if known_only:
            offered = {s.name for s in self.skills.choosable(version.spec.skills)}
            names = [n for n in names if n in offered]
        chosen = self.check_skills(version.spec.skills, names)
        if seen is None:
            graph = await self.agents.graph(thread.agent_id, thread.agent_version)
            state = await graph.aget_state({"configurable": {"thread_id": thread.id}})
            seen = model_view(state.values or {})
        present = {
            m.additional_kwargs.get("skill", {}).get("name") for m in seen if isinstance(m, HumanMessage)
        }
        added = [await self.skills.chosen_message(s) for s in chosen if s.name not in present]
        return chosen, added

    async def regenerate(self, principal: Principal, thread_id: str) -> Run:
        """Replace the last answer: a new run from the checkpoint holding the last user message."""
        thread = await self.thread_for(principal, thread_id, "update")
        if thread.status in ("busy", "interrupted"):
            raise Conflict("Finish or cancel the current run first", code="thread_busy")
        await self.check_use(principal, thread.agent_id)
        graph = await self.agents.graph(thread.agent_id, thread.agent_version)
        config = {"configurable": {"thread_id": thread.id}}
        messages = (await graph.aget_state(config)).values.get("messages", [])
        last_user = next((m for m in reversed(messages) if m.type == "human"), None)
        if last_user is None:
            raise Conflict("There is no answer to regenerate", code="nothing_to_regenerate")
        checkpoint_id: str | None = None
        async for snapshot in graph.aget_state_history(config):  # newest first
            values = snapshot.values.get("messages", [])
            if values and values[-1].id == last_user.id:
                checkpoint_id = snapshot.config["configurable"]["checkpoint_id"]  # keep the oldest
            elif checkpoint_id is not None:
                break
        if checkpoint_id is None:
            raise Conflict("There is no answer to regenerate", code="nothing_to_regenerate")
        run = await self._create_run(
            thread, input={"regenerate_from": checkpoint_id, "message_id": last_user.id}, regenerate=True
        )
        await self._submit(run)
        return run

    async def edit_message(self, principal: Principal, thread_id: str, message_id: str, text: str) -> Run:
        """Restart the conversation from an edited user message: a new run from the checkpoint just
        before it, so the message and everything after it leave the conversation."""
        thread = await self.thread_for(principal, thread_id, "update")
        if thread.status in ("busy", "interrupted"):
            raise Conflict("Finish or cancel the current run first", code="thread_busy")
        await self.check_use(principal, thread.agent_id)
        graph = await self.agents.graph(thread.agent_id, thread.agent_version)
        config = {"configurable": {"thread_id": thread.id}}
        messages = (await graph.aget_state(config)).values.get("messages", [])
        index = next((i for i, m in enumerate(messages) if m.id == message_id and m.type == "human"), None)
        if index is None:
            raise NotFound("User message not found", code="message_not_found")
        start = index  # the skills chosen with the message came just before it
        while start and messages[start - 1].additional_kwargs.get("skill"):
            start -= 1
        before = [m.id for m in messages[:start]]
        checkpoint_id: str | None = None
        values: dict[str, Any] = {}
        async for snapshot in graph.aget_state_history(config):  # newest first
            if [m.id for m in snapshot.values.get("messages", [])] == before:
                checkpoint_id, values = snapshot.config["configurable"]["checkpoint_id"], snapshot.values
                if not snapshot.next:  # a finished turn (or the empty thread): start here
                    break
        if checkpoint_id is None:
            raise Conflict("This message cannot be edited", code="message_not_editable")
        names = [s["name"] for s in messages[index].additional_kwargs.get("skills", [])]
        chosen, added = await self._chosen_skills(thread, names, model_view(values), known_only=True)
        message = user_message(text, chosen)
        run = await self._create_run(
            thread,
            input={"message": message, "skills": added, "edit_from": checkpoint_id},
            edit_of=message_id,
        )
        for skill in added:
            await self.events.append(thread.id, "message.completed", {"message": skill}, run_id=run.id)
        await self.events.append(thread.id, "message.completed", {"message": message}, run_id=run.id)
        await self._submit(run)
        return run

    async def _generate_title(self, thread_id: str, text: str, model_ref: str) -> None:
        """Title from the first user message, by the thread's model; the first line stays on failure."""
        assert self.models is not None
        try:
            model = await self.models.chat_model(model_ref)
            if not getattr(model, "generates_titles", True):
                return
            reply = await asyncio.wait_for(
                model.ainvoke([SystemMessage(TITLE_PROMPT), HumanMessage(text[:TITLE_INPUT_CHARS])]),
                TITLE_TIMEOUT_S,
            )
            title = _clean_title(text_of(reply.content))
            current = await self.repos.threads.get(thread_id)
            if not title or current is None or current.title not in (DEFAULT_TITLE, _title_from(text)):
                return
            await self.repos.threads.update(thread_id, title=title)
            await self.events.append(thread_id, "thread.updated", {"title": title})
        except Exception:
            log.warning("Title generation failed for thread %s", thread_id, exc_info=True)

    async def answer_inbox(
        self, principal: Principal, thread_id: str, answers: dict[str, Answer]
    ) -> Run | None:
        thread = await self.thread_for(principal, thread_id, "update")
        answers = await self._allow_for_thread(thread, answers)
        result = await self.inbox.answer(principal, thread.id, answers)
        if result is None:
            return None
        run = await self._create_run(
            thread, resume=result["resume"], parent_run_id=result["run_id"], from_interrupted=True
        )
        await self._submit(run)
        return run

    async def _allow_for_thread(self, thread: Thread, answers: dict[str, Answer]) -> dict[str, Answer]:
        """Tools approved with `allow_thread` run without asking for the rest of the thread; the run's
        other pending calls of those tools are approved with them."""
        tools: set[str] = set()
        run_id = None
        for item_id, answer in answers.items():
            item = await self.repos.inbox.get(item_id)
            if answer.allow_thread and answer.type == "approve" and item and item.kind == "tool_approval":
                tools.add(item.payload["action"]["name"])
                run_id = item.run_id
        if not tools or run_id is None:
            return answers
        await self.repos.threads.update(thread.id, allowed_tools=self.approvals.allow(thread, tools))
        others = {
            item.id: Answer(type="approve")
            for item in await self.repos.inbox.list_for_run(run_id)
            if item.status == "pending"
            and item.kind == "tool_approval"
            and item.payload["action"]["name"] in tools
            and item.id not in answers
        }
        return {**answers, **others}

    async def expire_inbox(self) -> None:
        """Expire overdue inbox items and resume the runs they were holding."""
        for settled in await self.inbox.expire_due():
            thread = await self.repos.threads.get(settled["thread_id"])
            if thread is None or thread.status != "interrupted":
                continue
            runs = await self.repos.runs.list_for_thread(thread.id, limit=20)
            if any(r.parent_run_id == settled["run_id"] for r in runs):
                continue  # already resumed (by another process)
            try:
                run = await self._create_run(
                    thread, resume=settled["resume"], parent_run_id=settled["run_id"], from_interrupted=True
                )
            except HargentError:
                log.warning("Could not resume thread %s after inbox expiry", thread.id, exc_info=True)
                continue
            await self._submit(run)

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
        regenerate: bool = False,
        edit_of: str | None = None,
    ) -> Run:
        agent = self.agents.get(thread.agent_id)
        # A model the agent no longer offers falls back to its default.
        allowed = thread.model_override in agent.spec.allowed_models
        model = thread.model_override if allowed else self.default_model_of(agent)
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
        data: dict[str, Any] = {"run_id": run.id, "parent_run_id": parent_run_id}
        if regenerate:
            data["regenerate"] = {"message_id": (input or {}).get("message_id")}
        if edit_of:
            data["edit"] = {"message_id": edit_of}  # this message and the later ones are replaced
        await self.events.append(thread.id, "run.created", data, run_id=run.id)
        return run

    async def create_scheduled(
        self,
        owner: Principal,
        agent_name: str,
        task: str,
        title: str,
        schedule_id: str,
        model: str | None = None,
    ) -> tuple[Run, dict[str, Any]]:
        """The new chat and pending run of a schedule's time, written in the caller's transaction; `announce`
        them once it is committed. `model`: the schedule's (a model the agent no longer offers: its
        default)."""
        agent = self.agents.get(agent_name)
        override = model if model in agent.spec.allowed_models else None
        thread = await self.repos.threads.create(
            agent_id=agent.name,
            agent_version=agent.version,
            owner_id=owner.id,
            title=title,
            schedule_id=schedule_id,
            model_override=override,
        )
        message = user_message(task, [])
        run = await self.repos.runs.create(
            thread_id=thread.id,
            agent_version=thread.agent_version,
            model=override or self.default_model_of(agent),
            status="pending",
            input={"message": message, "skills": [], "client_capabilities": []},
            source="schedule",
        )
        await self.repos.threads.update(thread.id, status="busy")
        return run, message

    async def announce(self, run: Run, message: dict[str, Any]) -> None:
        """Tell the chat about a run made by `create_scheduled`, and submit it."""
        if (thread := await self.repos.threads.get(run.thread_id)) is not None:
            await self.events.to_owner(thread, "thread.created")
        data = {"run_id": run.id, "parent_run_id": None}
        await self.events.append(run.thread_id, "run.created", data, run_id=run.id)
        await self.events.append(run.thread_id, "message.completed", {"message": message}, run_id=run.id)
        await self._submit(run)

    async def end_abandoned(self, run: Run, error: str) -> None:
        """A run whose worker kept stopping ended `failed` (set by the reaper); tell the thread and chat."""
        await self.repos.threads.update(run.thread_id, status="error")
        await self.events.append(
            run.thread_id, "run.failed", {"error": error, "code": "worker_stopped"}, run_id=run.id
        )

    async def _submit(self, run: Run) -> None:
        assert self.executor is not None, "RunService.executor not set"
        await self.executor.submit(RunJob(run_id=run.id, thread_id=run.thread_id, tenant_id=run.tenant_id))


class RunRunner:
    """Executes one run: graph stream → events; interrupts → inbox; final status."""

    def __init__(
        self,
        repos: Repositories,
        events: EventLog,
        inbox: InboxService,
        agents: AgentRegistry,
        *,
        max_steps: int = 200,
        timeout_s: float = 1800,
        price_of: PriceOf = lambda _ref: None,
        usage_view: UsageView | None = None,
        approvals: ThreadApprovals | None = None,
    ) -> None:
        self.repos = repos
        self.events = events
        self.inbox = inbox
        self.agents = agents
        self.max_steps = max_steps
        self.timeout_s = timeout_s
        self.price_of = price_of
        self.usage_view = usage_view
        self.approvals = approvals or ThreadApprovals(lambda _name: None)
        # Worker executor: true while a run is stopped to be handed to another worker (it must not end).
        self.handing_off: Callable[[str], bool] = lambda _run_id: False

    async def __call__(self, job: RunJob) -> None:
        if job.attempt == 0:  # the local executor: claim it here
            if not await self.repos.runs.transition(job.run_id, ["pending"], "running", started_at=utcnow()):
                return  # cancelled before it started
        run = await self.repos.runs.get(job.run_id)
        thread = await self.repos.threads.get(job.thread_id)
        assert run is not None and thread is not None
        if run.status != "running":
            return
        translator = LangGraphTranslator(
            self.events, thread.id, run.id, model=run.model or "", view=self.usage_view
        )
        attempt = max(job.attempt, 1)
        await translator.emit("run.started", {"run_id": run.id, "model": run.model, "attempt": attempt})
        max_steps, timeout_s = await self._limits(thread, run)
        left = timeout_s  # the time limit counts from the first start, not from each attempt
        if run.started_at is not None:
            left = max(timeout_s - (utcnow() - as_utc(run.started_at)).total_seconds(), 0.001)
        deadline = asyncio.timeout(left)
        try:
            async with deadline:
                await self._execute(run, thread, translator, max_steps, again=attempt > 1)
        except asyncio.CancelledError:
            await translator.flush()
            if self.handing_off(run.id):
                raise  # another worker goes on from the last checkpoint
            await self._finish(run, thread, "cancelled", "run.cancelled", {"reason": "cancelled"}, translator)
            raise
        except Exception as exc:
            await translator.flush()
            if isinstance(exc, GraphRecursionError):
                code, error = "step_limit", f"The agent stopped after {max_steps} steps, its step limit."
            elif isinstance(exc, TimeoutError) and deadline.expired():
                code, error = "time_limit", f"The agent stopped after {_duration(timeout_s)}, its time limit."
            else:
                log.exception("Run %s failed", run.id)
                code, error = "run_failed", str(exc)[:2000]
            await self._finish(
                run, thread, "failed", "run.failed", {"error": error, "code": code}, translator, error=error
            )

    async def _record_usage(self, run: Run, thread: Thread, translator: LangGraphTranslator) -> None:
        """One usage row per model the run called, whatever its outcome (the tokens were spent)."""
        rows = [
            {
                "run_id": run.id,
                "thread_id": thread.id,
                "user_id": thread.owner_id,
                "agent_id": thread.agent_id,
                **usage.model_dump(),
                "cost": usage.cost(self.price_of(usage.model)),
            }
            for usage in translator.usage.values()
        ]
        if rows:
            await self.repos.usage.add(rows)

    async def _limits(self, thread: Thread, run: Run) -> tuple[int, float]:
        """The run's step and time limits: the agent version's, else the server's."""
        try:
            limits = (await self.agents.version(thread.agent_id, run.agent_version)).spec.limits
        except Exception:  # the graph lookup in _execute reports a missing agent
            return self.max_steps, self.timeout_s
        return limits.max_steps or self.max_steps, limits.timeout_s or self.timeout_s

    async def _timezone(self, run: Run) -> str | None:
        """The time zone the chat sent with the message this run answers (a resumed run looks at the run it
        resumes)."""
        current: Run | None = run
        for _ in range(20):
            if current is None:
                return None
            if tz := (current.input or {}).get("timezone"):
                return str(tz)
            if current.parent_run_id is None:
                return None
            current = await self.repos.runs.get(current.parent_run_id)
        return None

    async def _execute(
        self,
        run: Run,
        thread: Thread,
        translator: LangGraphTranslator,
        max_steps: int,
        *,
        again: bool = False,
    ) -> None:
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
            timezone=await self._timezone(run),
        )
        config = {
            "configurable": {"thread_id": thread.id},
            "recursion_limit": max_steps,
            "metadata": {"run_id": run.id, "user_id": owner.id},
        }
        run_input = run.input or {}
        if run.resume:
            graph_input: Any = Command(resume=run.resume)
        elif "regenerate_from" in run_input:
            graph_input = None  # replay from the checkpoint holding the last user message
            config["configurable"]["checkpoint_id"] = run_input["regenerate_from"]
        else:
            added = [*map(skill_message, run_input.get("skills", [])), human_message(run_input["message"])]
            graph_input = {"messages": added}
            if "edit_from" in run_input:  # fork before the edited message
                config["configurable"]["checkpoint_id"] = run_input["edit_from"]
        if again and await self._started_before(graph, thread, run):
            # Running again (its worker stopped): go on from the run's last checkpoint, without its input.
            graph_input = None
            config["configurable"].pop("checkpoint_id", None)
        # Telemetry: a turn is one trace; its first root span is stored and the later parts start under it.
        traceparent = run.trace_context or await self._parent_trace(run)
        if traceparent and traceparent != run.trace_context:
            await self.repos.runs.update(run.id, trace_context=traceparent)
        root = None if traceparent else uuid4()  # the LangChain run id of the turn's first root span
        while True:
            if root is not None:
                config["run_id"] = root
            try:
                with continued(traceparent):
                    async for chunk in graph.astream(
                        graph_input, config, context=ctx, stream_mode=STREAM_MODES, subgraphs=True
                    ):
                        if root is not None:
                            traceparent, root = capture(root), None
                            if traceparent:
                                await self.repos.runs.update(run.id, trace_context=traceparent)
                        await translator.feed(chunk)
            except asyncio.CancelledError:  # stopped by the user or the time limit
                if not self.handing_off(run.id):
                    await self._keep_unfinished(graph, thread, translator)
                raise
            config.pop("run_id", None)
            await translator.flush()

            state = await graph.aget_state(config)
            interrupts = list(state.interrupts) or list(translator.interrupts.values())
            if not interrupts:
                break
            messages = state.values.get("messages", [])
            last_ai = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
            tool_calls = list(last_ai.tool_calls) if last_ai else []
            tool_calls += translator.subagent_tool_calls.values()
            run_now = await self.repos.runs.get(run.id)
            assert run_now is not None
            items = await self.inbox.create_items(
                run_now, interrupts, tool_calls, allowed=lambda tool: self.approvals.allowed(thread, tool)
            )
            if all(i.status == "resolved" for i in items):  # every call was allowed for the thread
                graph_input = Command(resume=resume_map(items))
                translator.interrupts.clear()
                config["configurable"].pop("checkpoint_id", None)
                continue
            await self._finish(
                run,
                thread,
                "interrupted",
                "run.interrupted",
                {"interrupt_ids": [i.id for i in interrupts]},
                translator,
            )
            return
        await self._finish(
            run, thread, "completed", "run.completed", {"usage": translator.totals()}, translator
        )

    async def _parent_trace(self, run: Run) -> str | None:
        """The trace of the run this one resumes."""
        parent = await self.repos.runs.get(run.parent_run_id) if run.parent_run_id else None
        return parent.trace_context if parent else None

    async def _started_before(self, graph: Any, thread: Thread, run: Run) -> bool:
        """Whether the thread's latest checkpoint was written by this run (an earlier attempt)."""
        state = await graph.aget_state({"configurable": {"thread_id": thread.id}})
        return bool(state.metadata) and state.metadata.get("run_id") == run.id

    async def _keep_unfinished(self, graph: Any, thread: Thread, translator: LangGraphTranslator) -> None:
        """Save what a stopped answer had streamed (text and reasoning), so it survives a reload."""
        messages = translator.unfinished()
        if not messages:
            return
        try:
            await graph.aupdate_state({"configurable": {"thread_id": thread.id}}, {"messages": messages})
        except Exception:
            log.warning("Could not save the stopped answer of thread %s", thread.id, exc_info=True)
            return
        for message in messages:
            await translator.complete(message)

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
                run.id, ["running"], status, ended_at=utcnow(), error=error
            )
            if changed:
                await self.repos.threads.update(thread.id, status=thread_status)
                await self._record_usage(run, thread, translator)
        if not changed:
            return
        # The title first: whoever sees the run end sees the thread's title too.
        message = (run.input or {}).get("message")
        if status == "completed" and message:
            current = await self.repos.threads.get(thread.id)
            if current is not None and current.title == DEFAULT_TITLE:
                title = _title_from(message["content"])
                await self.repos.threads.update(thread.id, title=title)
                await self.events.append(thread.id, "thread.updated", {"title": title}, run_id=run.id)
        await translator.emit(event, data)


def _duration(seconds: float) -> str:
    if seconds >= 60 and seconds % 60 == 0:
        minutes = int(seconds // 60)
        return f"{minutes} minute{'s' if minutes > 1 else ''}"
    return f"{seconds:g} seconds"


def _title_from(text: str) -> str:
    line = " ".join(text.split())
    return line if len(line) <= TITLE_LENGTH else line[: TITLE_LENGTH - 1].rstrip() + "…"


def _clean_title(text: str) -> str:
    line = next((ln for ln in text.strip().splitlines() if ln.strip()), "")
    line = line.strip().strip("\"'*#`").strip()
    return line if len(line) <= TITLE_LENGTH else line[: TITLE_LENGTH - 1].rstrip() + "…"


def skill_message(added: dict[str, Any]) -> HumanMessage:
    """A skill the user chose, as the message the model reads (marked by `skill`; the chat hides it)."""
    return HumanMessage(content=added["content"], id=added["id"], additional_kwargs={"skill": added["skill"]})


def user_message(text: str, skills: list[Skill]) -> dict[str, Any]:
    """A user message; `skills`: those chosen with it, shown above it in the chat."""
    message: dict[str, Any] = {"id": f"msg_{new_id()}", "role": "user", "content": text}
    if skills:
        message["skills"] = [{"name": s.name, "description": s.description} for s in skills]
    return message


def human_message(message: dict[str, Any]) -> HumanMessage:
    extra = {"skills": message["skills"]} if message.get("skills") else {}
    return HumanMessage(content=message["content"], id=message["id"], additional_kwargs=extra)


def model_view(values: dict[str, Any]) -> list[AnyMessage]:
    """The messages the model sees in a thread state: after a summary, those it kept."""
    messages = values.get("messages", [])
    if event := values.get("_summarization_event"):
        from deepagents.middleware.summarization import SummarizationMiddleware

        return SummarizationMiddleware._apply_event_to_messages(messages, event)
    return messages
