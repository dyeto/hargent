"""LangChain messages → JSON shape used by events and the history API."""

from __future__ import annotations

from typing import Any

from deepagents.middleware.filesystem import sanitize_tool_call_id
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage

from hargent.domain.usage import Usage

LARGE_RESULTS = "/large_tool_results/"


def text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        return "".join(parts)
    return ""


def reasoning_of(message: BaseMessage) -> str:
    """Reasoning from content blocks (Anthropic, Google, OpenAI Responses) or from the
    `reasoning_content` field OpenAI-compatible providers send."""
    parts = []
    if isinstance(message.content, list):
        for block in message.content:
            if isinstance(block, dict) and block.get("type") in ("reasoning", "thinking"):
                parts.append(block.get("reasoning") or block.get("thinking") or "")
    extra = message.additional_kwargs.get("reasoning_content")
    if isinstance(extra, str):
        parts.append(extra)
    return "".join(parts)


def role_of(message: BaseMessage) -> str:
    if isinstance(message, HumanMessage):
        return "user"
    if isinstance(message, AIMessage):
        return "assistant"
    if isinstance(message, ToolMessage):
        return "tool"
    if isinstance(message, SystemMessage):
        return "system"
    return message.type


def stored_result(message: ToolMessage, files: dict[str, Any] | None) -> tuple[str, str] | None:
    """(path, content) of a tool result stored as a file because it was too large for the model."""
    path = f"{LARGE_RESULTS}{sanitize_tool_call_id(message.tool_call_id)}"
    data = (files or {}).get(path)
    if not isinstance(data, dict) or not isinstance(data.get("content"), str):
        return None
    return path, data["content"]


def serialize_message(
    message: BaseMessage, files: dict[str, Any] | None = None, model: str = ""
) -> dict[str, Any]:
    """`files`: the graph's files; a tool result stored there is shown in full (the model saw a preview).
    `model`: the model ref for responses that do not record theirs (usage)."""
    out: dict[str, Any] = {"id": message.id, "role": role_of(message), "content": text_of(message.content)}
    if isinstance(message, AIMessage):
        out["tool_calls"] = [
            {"id": c["id"], "name": c["name"], "args": c["args"]} for c in message.tool_calls
        ]
        if reasoning := reasoning_of(message):
            out["reasoning"] = reasoning
        if usage := Usage.of(message, default_model=model):
            out["usage"] = usage.model_dump()
    if isinstance(message, HumanMessage) and (skill := message.additional_kwargs.get("skill")):
        out["skill"] = skill  # a skill the user chose, as the model reads it: hidden in the chat
    if isinstance(message, HumanMessage) and (skills := message.additional_kwargs.get("skills")):
        out["skills"] = skills  # the skills chosen with this message: shown above it
    if isinstance(message, ToolMessage):
        out["tool_call_id"] = message.tool_call_id
        out["name"] = message.name
        out["status"] = message.status
        if stored := stored_result(message, files):
            out["stored_as"], out["content"] = stored
    return out
