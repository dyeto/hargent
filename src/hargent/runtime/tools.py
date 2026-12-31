"""DefaultToolProvider: an agent's tools from every source (MCP, code, built-in)."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from fnmatch import fnmatchcase
from typing import TYPE_CHECKING

from langchain_core.tools import BaseTool

from hargent.domain.agent import AgentSpec, CodeTools, SubagentSpec
from hargent.domain.tools import BUILTIN_TOOLS, ToolInfo, Toolset
from hargent.mcp.provider import McpToolProvider
from hargent.runtime.ask_user import NAME as ASK_USER
from hargent.runtime.ask_user import TITLE as ASK_USER_TITLE
from hargent.runtime.ask_user import ask_user_tool
from hargent.schedules.tools import TITLES as SCHEDULE_TITLES
from hargent.schedules.tools import schedule_tools

if TYPE_CHECKING:
    from hargent.schedules.service import ScheduleService

TASK_TITLE = "Hand a task to a subagent"
log = logging.getLogger(__name__)


class DefaultToolProvider:
    def __init__(self, mcp: McpToolProvider) -> None:
        self.mcp = mcp
        self.schedules: ScheduleService | None = None  # set by Hargent

    async def tools_for(
        self, spec: AgentSpec | SubagentSpec, code: Sequence[CodeTools] = (), mcp: bool = True
    ) -> list[BaseTool]:
        """Tools Hargent binds into the graph; built-in tools come from the agent framework."""
        tools = await self.mcp.tools(spec.tools.mcp) if mcp else []
        tools = [*tools, *(t for source in code for t in source.tools)]
        if _asks_user(spec):
            tools.append(ask_user_tool())
        if names := self._schedule_tools(spec):
            assert self.schedules is not None
            tools.extend(schedule_tools(self.schedules, names))
        return tools

    def _schedule_tools(self, spec: AgentSpec | SubagentSpec) -> list[str]:
        """The agent's `schedules` tools, while schedules are on (subagents have none)."""
        if not isinstance(spec, AgentSpec) or spec.builtin_tools is None:
            return []
        names = spec.builtin_tools.enabled_in("schedules")
        if names and (self.schedules is None or not self.schedules.enabled):
            log.info("Schedules are turned off: agent tools %s are left out", names)
            return []
        return names

    async def mcp_tools(self, spec: AgentSpec | SubagentSpec) -> list[tuple[ToolInfo, BaseTool]]:
        return await self.mcp.current(spec.tools.mcp)

    async def toolsets(self, spec: AgentSpec | SubagentSpec) -> list[Toolset]:
        return await self.mcp.toolsets(spec.tools.mcp)

    async def catalog_for(
        self, spec: AgentSpec | SubagentSpec, code: Sequence[CodeTools] = (), mcp: bool = True
    ) -> list[ToolInfo]:
        infos = await self.mcp.infos(spec.tools.mcp) if mcp else []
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
        scheduling = set(self._schedule_tools(spec))
        infos.extend(
            ToolInfo(name=n, source="builtin")
            for n in builtin
            if n not in BUILTIN_TOOLS["schedules"] or n in scheduling
        )
        # They ask for approval themselves, showing the schedule in words.
        for info in infos:
            if info.name in scheduling:
                info.title, info.approval = SCHEDULE_TITLES[info.name], False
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
