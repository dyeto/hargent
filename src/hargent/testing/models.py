"""Chat models for development and tests (no API key needed)."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any, ClassVar

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.tools import BaseTool
from pydantic import PrivateAttr

from hargent.events.messages import text_of


class _ToolAwareModel(BaseChatModel):
    tool_names: list[str] = []
    generates_titles: ClassVar[bool] = False  # titles fall back to the first line of the message

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> _ToolAwareModel:
        names = [
            t.name if isinstance(t, BaseTool) else getattr(t, "__name__", None) or t.get("name")
            for t in tools
        ]
        return self.model_copy(update={"tool_names": [n for n in names if n]})

    def _respond(self, messages: list[BaseMessage]) -> AIMessage:
        raise NotImplementedError

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=self._respond(messages))])

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        yield from _chunks(self._respond(messages))

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        for chunk in _chunks(self._respond(messages)):
            if run_manager:
                await run_manager.on_llm_new_token(text_of(chunk.message.content), chunk=chunk)
            yield chunk


def _chunks(message: AIMessage) -> Iterator[ChatGenerationChunk]:
    if reasoning := message.additional_kwargs.get("reasoning_content"):
        yield ChatGenerationChunk(
            message=AIMessageChunk(content="", additional_kwargs={"reasoning_content": reasoning})
        )
    text = text_of(message.content)
    words = text.split(" ") if text else []
    for i, word in enumerate(words):
        yield ChatGenerationChunk(message=AIMessageChunk(content=word if i == 0 else " " + word))
    tool_call_chunks = [
        {
            "name": c["name"],
            "args": json.dumps(c["args"]),
            "id": c["id"],
            "index": i,
            "type": "tool_call_chunk",
        }
        for i, c in enumerate(message.tool_calls)
    ]
    usage = {"input_tokens": 10, "output_tokens": max(1, len(words)), "total_tokens": 10 + max(1, len(words))}
    yield ChatGenerationChunk(
        message=AIMessageChunk(
            content="", tool_call_chunks=tool_call_chunks, usage_metadata=usage, chunk_position="last"
        )
    )


class EchoChatModel(_ToolAwareModel):
    """Development model (`HARGENT_DEFAULT_MODEL=fake`).

    - `/tools` lists the tools bound to the agent.
    - `/tool <name> {json args}` calls a tool; several commands joined by ` ; ` run one after another.
    - `/think <text>` reasons briefly, then echoes the text.
    - Anything else is echoed back. After the last tool result, the model reports it.
    """

    @property
    def _llm_type(self) -> str:
        return "hargent-echo"

    def _respond(self, messages: list[BaseMessage]) -> AIMessage:
        last = messages[-1] if messages else HumanMessage("")
        if isinstance(last, ToolMessage):
            human = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), HumanMessage(""))
            commands = text_of(human.content).strip().split(" ; ")
            done = 0
            for m in reversed(messages):
                if isinstance(m, HumanMessage):
                    break
                done += isinstance(m, ToolMessage)
            if done < len(commands) and commands[done].startswith("/tool "):
                return self._command(commands[done])
            status = "failed" if last.status == "error" else "returned"
            return AIMessage(content=f"Tool `{last.name}` {status}: {text_of(last.content)}")
        text = text_of(last.content).strip()
        if text == "/tools":
            listing = ", ".join(f"`{n}`" for n in self.tool_names) or "none"
            return AIMessage(content=f"Available tools: {listing}")
        if text.startswith("/think "):
            topic = text[len("/think ") :]
            return AIMessage(
                content=f"Echo: {topic}", additional_kwargs={"reasoning_content": f"The user said “{topic}”."}
            )
        return self._command(text.split(" ; ")[0])

    def _command(self, text: str) -> AIMessage:
        if text.startswith("/tool "):
            name, _, raw = text[len("/tool ") :].strip().partition(" ")
            try:
                args = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                return AIMessage(content=f"Invalid JSON arguments for `{name}`: {raw}")
            if name not in self.tool_names:
                return AIMessage(content=f"Unknown tool `{name}`. Type /tools to list tools.")
            call_id = f"call_{uuid.uuid4().hex[:12]}"
            return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])
        return AIMessage(content=f"Echo: {text}" if text else "Hello! Type /tools to list tools.")


Script = AIMessage | Callable[[list[BaseMessage]], AIMessage]


class ScriptedChatModel(_ToolAwareModel):
    """Returns scripted responses in order (tests). A response may be a callable of the messages."""

    script: list[Any]
    _index: list[int] = PrivateAttr(default_factory=lambda: [0])

    @property
    def _llm_type(self) -> str:
        return "hargent-scripted"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> ScriptedChatModel:
        return self  # keep one shared position in the script

    def _respond(self, messages: list[BaseMessage]) -> AIMessage:
        i = self._index[0]
        if i >= len(self.script):
            raise RuntimeError(f"ScriptedChatModel: no response left (called {i + 1} times)")
        self._index[0] += 1
        item = self.script[i]
        return item(messages) if callable(item) else item
