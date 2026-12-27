"""DefaultToolProvider: an agent's tools from every source (MCP, code, built-in)."""

from __future__ import annotations

from collections.abc import Sequence
from fnmatch import fnmatchcase

from langchain_core.tools import BaseTool

from hargent.domain.agent import AgentSpec, CodeTools, SubagentSpec
from hargent.domain.tools import ToolInfo
from hargent.mcp.provider import McpToolProvider
from hargent.runtime.ask_user import NAME as ASK_USER
from hargent.runtime.ask_user import TITLE as ASK_USER_TITLE
from hargent.runtime.ask_user import ask_user_tool

TASK_TITLE = "Hand a task to a subagent"


class DefaultToolProvider:
    def __init__(self, mcp: McpToolProvider) -> None:
        self.mcp = mcp

    async def tools_for(
        self, spec: AgentSpec | SubagentSpec, code: Sequence[CodeTools] = ()
    ) -> list[BaseTool]:
        """Tools Hargent binds into the graph; built-in tools come from the agent framework."""
        tools = await self.mcp.tools(spec.tools.mcp)
        tools = [*tools, *(t for source in code for t in source.tools)]
        if _asks_user(spec):
            tools.append(ask_user_tool())
        return tools

    async def catalog_for(
        self, spec: AgentSpec | SubagentSpec, code: Sequence[CodeTools] = ()
    ) -> list[ToolInfo]:
        infos = await self.mcp.infos(spec.tools.mcp)
        for source in code:
            for tool in source.tools:
                infos.append(
                    ToolInfo(
                        name=tool.name,
                        description=tool.description,
                        source="code",
                        approval=None
                        if source.approval is None
                        else any(fnmatchcase(tool.name, s) for s in source.approval),
                    )
                )
        builtin = spec.builtin_tools.enabled() if spec.builtin_tools else []
        infos.extend(ToolInfo(name=n, source="builtin") for n in builtin)
        if isinstance(spec, AgentSpec) and spec.subagents:
            infos.append(ToolInfo(name="task", title=TASK_TITLE, source="builtin", approval=False))
        if _asks_user(spec):
            infos.append(ToolInfo(name=ASK_USER, title=ASK_USER_TITLE, source="builtin", approval=False))
        names = [i.name for i in infos]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            raise ValueError(f"Duplicate tool names {duplicates}")
        return infos


def _asks_user(spec: AgentSpec | SubagentSpec) -> bool:
    return isinstance(spec, AgentSpec) and spec.human_in_the_loop.ask_user
