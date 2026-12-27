"""`ask_user`: the model asks the user a question; the run waits for the answer (a `question` inbox item)."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool
from langgraph.types import interrupt

NAME = "ask_user"
TITLE = "Ask a question"


@tool(NAME)
def ask_user(question: str, options: list[str] | None = None) -> str:
    """Ask the user a question and wait for the answer. Use it when you need information or a decision
    only the user can give; do not guess. `options`: short answers the user can pick from (they may still
    answer something else)."""
    answer = interrupt({"kind": "question", "question": question, "options": options or []})
    return answer if isinstance(answer, str) else str(answer)


def ask_user_tool() -> BaseTool:
    return ask_user
