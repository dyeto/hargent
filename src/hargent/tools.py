"""Tool sources for agents declared in code: each helper returns one item of `Agent.tools`."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.tools import BaseTool, tool

from hargent.domain.agent import CodeTools, McpTools, McpToolsRef

_GLOB_CHARS = set("*?[")


def mcp_tools(
    server: str,
    *,
    include: list[str] | None = None,
    exclude: list[str] | None = None,
    approval: list[str] | None = None,
    always_load: list[str] | None = None,
) -> McpTools:
    """Use the tools of an MCP server declared in `Hargent(mcp_servers=[...])`, by name.

    `include` / `exclude` / `approval` / `always_load` take tool names, globs or tags (`@read_only`,
    `@write`, `@destructive`). Without `approval`, tools that are not read-only ask for approval.
    `always_load`: tools sent to the model from the start when the agent loads the server's tools when
    needed (`toolsets`).
    """
    return McpTools(
        McpToolsRef(
            server=server,
            include=include or ["*"],
            exclude=exclude or [],
            approval=approval,
            always_load=always_load or [],
        )
    )


def code_tools(
    tools: Sequence[Callable[..., Any] | BaseTool], *, approval: list[str] | None = None
) -> CodeTools:
    """Use Python functions and LangChain tools (`@tool`, `BaseTool`, toolkit tools).

    For a function, the tool name is the function name, the description and argument
    descriptions come from a Google-style docstring (`Args:`) or `Annotated[...]` hints, and the
    schema from the type hints. A parameter `runtime: ToolRuntime` is injected and hidden from
    the model; `runtime.context` is the run's `RunContext` (user, thread, locale).
    Code tools ask for approval only when listed in `approval` (names or globs).
    """
    converted = tuple(_as_tool(t) for t in tools)
    names = [t.name for t in converted]
    for selector in approval or []:
        if not (_GLOB_CHARS & set(selector)) and selector not in names:
            raise ValueError(f"code_tools approval: '{selector}' is not one of {names}")
    return CodeTools(tools=converted, approval=tuple(approval) if approval is not None else None)


def _as_tool(item: Callable[..., Any] | BaseTool) -> BaseTool:
    if isinstance(item, BaseTool):
        return item
    if not callable(item):
        raise TypeError(f"code_tools: expected a function or a LangChain tool, got {item!r}")
    if not (item.__doc__ or "").strip():
        raise ValueError(
            f"code_tools: '{getattr(item, '__name__', item)}' needs a docstring (tool description)"
        )
    has_args = "Args:" in (item.__doc__ or "")
    try:
        return tool(item, parse_docstring=has_args, error_on_invalid_docstring=has_args)
    except ValueError as err:
        raise ValueError(f"code_tools: '{item.__name__}': {err}") from err
