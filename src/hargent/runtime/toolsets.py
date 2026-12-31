"""ToolsetMiddleware: a built-in agent's MCP tools at each model call; toolsets loaded when needed."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, NotRequired

from langchain.agents.middleware import (
    AgentMiddleware,
    AgentState,
    InterruptOnConfig,
    ModelRequest,
    ModelResponse,
)
from langchain.agents.middleware.types import OmitFromInput, ToolCallRequest
from langchain.tools import ToolRuntime
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, StructuredTool
from langgraph.types import Command
from pydantic import BaseModel, Field

from hargent.domain.agent import AgentSpec
from hargent.domain.tools import ToolInfo, Toolset, first_sentence
from hargent.interfaces.policy_provider import PolicyProvider
from hargent.interfaces.tool_provider import ToolProvider

LOAD_TOOLSET = "load_toolset"
LOAD_ALL = 15  # a toolset of at most this many tools loads whole
PAGE = 25  # tools per page of a larger toolset
SHORT_CHARS = 100  # a tool's description in a listing


def _merge(old: dict[str, list[str]] | None, new: dict[str, list[str]] | None) -> dict[str, list[str]]:
    out = {name: list(tools) for name, tools in (old or {}).items()}
    for name, tools in (new or {}).items():
        out[name] = [*out.get(name, []), *(t for t in tools if t not in out.get(name, []))]
    return out


class ToolsetState(AgentState[Any]):
    loaded_tools: Annotated[NotRequired[dict[str, list[str]]], OmitFromInput, _merge]
    """Tools loaded with `load_toolset`, by toolset (model-facing names)."""


class LoadToolsetInput(BaseModel):
    toolset: str = Field(description="A toolset listed under Toolsets.")
    tools: list[str] | None = Field(
        default=None, description="Names of the tools to load. Leave out to load a small toolset whole."
    )
    page: int = Field(default=1, ge=1, description="Page of the list of a large toolset.")


DESCRIPTION = (
    "Load the tools of a toolset listed under Toolsets, to call them. A small toolset loads whole; for a "
    "large one you get its list, then load the tools you need with `tools`."
)


def short(info: ToolInfo) -> str:
    """A tool in a listing: the first sentence of its description, else its title, else its name."""
    return first_sentence(info.description, SHORT_CHARS) or info.title or info.name


@dataclass
class _Tools:
    """The MCP tools of one model call."""

    toolsets: list[Toolset]
    deferred: list[Toolset]  # listed under *Toolsets*, loaded with `load_toolset`
    send: list[tuple[ToolInfo, BaseTool]]


class ToolsetMiddleware(AgentMiddleware[ToolsetState, Any, Any]):
    """Adds the agent's MCP tools to each model request, as their servers list them now (a user who just
    connected, a server listing new tools), and runs them: they are not part of the compiled graph.

    Toolsets (MCP servers) are direct (their tools always sent) or deferred (listed in the prompt; the model
    loads their tools with `load_toolset`). Pinned tools (`always_load`), loaded tools and tools the chat
    has called are always sent."""

    state_schema = ToolsetState

    def __init__(self, tools: ToolProvider, spec: AgentSpec, threshold_tokens: int = 5000) -> None:
        super().__init__()
        self.provider = tools
        self.spec = spec
        self.threshold_tokens = threshold_tokens
        self.tools = [self._load_tool()] if spec.tools.mcp and spec.toolsets != "off" else []

    def deferred(self, toolsets: list[Toolset]) -> list[Toolset]:
        mode = self.spec.toolsets
        if mode == "off":
            return []
        if mode == "on" or sum(s.tokens for s in toolsets) > self.threshold_tokens:
            return toolsets
        return [s for s in toolsets if s.tools is None]  # listed, so the agent can ask the user to connect

    async def current(self, state: Any) -> _Tools:
        """The MCP tools sent to the model: at a model call, or after it (approvals, tool calls), those sent
        to the call that made the latest tool calls."""
        toolsets = await self.provider.toolsets(self.spec)
        deferred = self.deferred(toolsets)
        names = {s.name for s in deferred}
        loaded: dict[str, list[str]] = state.get("loaded_tools") or {}
        messages = state.get("messages", [])
        if messages and isinstance(messages[-1], AIMessage):
            messages = messages[:-1]  # its calls were made with the tools sent before them
        called = {call["name"] for m in messages if isinstance(m, AIMessage) for call in m.tool_calls}
        send = [
            (info, tool)
            for toolset in toolsets
            for info, tool in toolset.tools or []
            if toolset.name not in names
            or info.name in toolset.pinned
            or info.name in loaded.get(toolset.name, ())
            or info.name in called
        ]
        return _Tools(toolsets, deferred, send)

    async def awrap_model_call(
        self, request: ModelRequest, handler: Callable[[ModelRequest], Awaitable[ModelResponse]]
    ) -> ModelResponse:
        now = await self.current(request.state)
        tools = [*request.tools, *(tool for _, tool in now.send)]
        if not now.deferred:
            tools = [t for t in tools if getattr(t, "name", None) != LOAD_TOOLSET]
            return await handler(request.override(tools=tools))
        lines = "\n".join(f"- {s.name}: {s.summary}" for s in now.deferred)
        listing = f"Toolsets (call {LOAD_TOOLSET} to use one):\n{lines}"
        system = _append(request.system_message, listing)
        return await handler(request.override(tools=tools, system_message=system))

    async def awrap_tool_call(
        self,
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        if request.tool is None:
            name = request.tool_call["name"]
            now = await self.current(request.state)
            sent = next((t for i, t in now.send if i.name == name), None)
            if sent is not None:
                return await handler(request.override(tool=sent))
            toolset = next((s for s in now.toolsets for i, _ in s.tools or [] if i.name == name), None)
            if toolset is not None:
                # Listed, not loaded: the model had no schema. Load it; the model calls it again with one.
                text = f"{name} was not loaded, so it did not run. It is loaded now: call it again."
                message = ToolMessage(text, tool_call_id=request.tool_call["id"], name=name, status="error")
                return Command(update={"loaded_tools": {toolset.name: [name]}, "messages": [message]})
        return await handler(request)

    def approvals(self, policy: PolicyProvider) -> Callable[[Any], Awaitable[dict[str, InterruptOnConfig]]]:
        """The approval rules of the MCP tools sent to the model (a tool that was not sent does not run)."""

        async def rules(state: Any) -> dict[str, InterruptOnConfig]:
            return policy.interrupt_on([info for info, _ in (await self.current(state)).send])

        return rules

    def _load_tool(self) -> BaseTool:
        async def load_toolset(
            runtime: ToolRuntime, toolset: str, tools: list[str] | None = None, page: int = 1
        ) -> Command[Any] | str:
            return await self.load(runtime, toolset, tools, page)

        return StructuredTool.from_function(
            coroutine=load_toolset, name=LOAD_TOOLSET, description=DESCRIPTION, args_schema=LoadToolsetInput
        )

    async def load(
        self, runtime: ToolRuntime, name: str, wanted: Sequence[str] | None, page: int
    ) -> Command[Any] | str:
        toolsets = await self.provider.toolsets(self.spec)
        found = next((s for s in toolsets if s.name == name), None)
        if found is None:
            names = ", ".join(s.name for s in toolsets) or "none"
            return f"There is no toolset '{name}'. Toolsets: {names}."
        if found.connect is not None:
            if not await found.connect(runtime.context.principal.id):
                return f"The user did not connect their {found.title} account, so its tools are not loaded."
            if found.tools is None:  # the user's connection lists them
                found = next(s for s in await self.provider.toolsets(self.spec) if s.name == name)
        if found.tools is None:
            return f"The tools of {found.title} cannot be listed now; try again later."
        infos = [info for info, _ in found.tools]
        if not wanted and len(infos) > LOAD_ALL:
            return _page(found.name, infos, page)
        unknown: list[str] = []
        if wanted:
            by_name = {**{i.tool: i for i in infos}, **{i.name: i for i in infos}}
            unknown = [w for w in wanted if w not in by_name]
            chosen = list({by_name[w].name: by_name[w] for w in wanted if w in by_name}.values())
        else:
            chosen = infos
        already = set((runtime.state.get("loaded_tools") or {}).get(name, []))
        new = [i for i in chosen if i.name not in already]
        text = _loaded(found.name, chosen, new, whole=not wanted)
        if unknown:
            text += (
                f" {found.name} has no tool {', '.join(unknown)}; call {LOAD_TOOLSET} with no `tools` for its"
                " list."
            )
        message = ToolMessage(text, tool_call_id=runtime.tool_call_id, name=LOAD_TOOLSET)
        return Command(update={"loaded_tools": {name: [i.name for i in new]}, "messages": [message]})


def _listing(infos: Sequence[ToolInfo]) -> str:
    return ", ".join(f"{i.name} ({short(i)})" for i in infos)


def _loaded(toolset: str, chosen: list[ToolInfo], new: list[ToolInfo], whole: bool) -> str:
    if not chosen:
        return f"No tool of {toolset} was loaded."
    if not new:
        return f"Already loaded: {', '.join(i.name for i in chosen)}. You can call them."
    if whole:
        return f"Loaded {toolset}'s {_count(new)}: {_listing(new)}. You can call them now."
    return f"Loaded {_count(new)} from {toolset}: {', '.join(i.name for i in new)}. You can call them now."


def _count(tools: Sequence[ToolInfo]) -> str:
    return "1 tool" if len(tools) == 1 else f"{len(tools)} tools"


def _page(toolset: str, infos: list[ToolInfo], page: int) -> str:
    pages = -(-len(infos) // PAGE)
    page = min(page, pages)
    shown = infos[(page - 1) * PAGE : page * PAGE]
    more = f", or page={page + 1} for more" if page < pages else ""
    where = f". Page {page}/{pages}" if pages > 1 else ""
    return (
        f"{toolset} has {len(infos)} tools, too many to load at once{where}: {_listing(shown)}. "
        f'Listed tools cannot be called until loaded: call {LOAD_TOOLSET} with toolset="{toolset}" and '
        f"tools=[...] to load the ones you need{more}."
    )


def _append(system: SystemMessage | None, text: str) -> SystemMessage:
    if system is None:
        return SystemMessage(content=text)
    return SystemMessage(content=[*system.content_blocks, {"type": "text", "text": f"\n\n{text}"}])
