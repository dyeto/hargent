"""Minimal OpenAI-compatible chat completions server (streaming), recording requests.

- last message from a tool → "Got: <tool result>"
- user message "call <tool> <json args>" → a tool call
- anything else → "Hi from <model>"
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse


def build_fake_openai() -> tuple[FastAPI, list[dict[str, Any]]]:
    app = FastAPI()
    requests: list[dict[str, Any]] = []

    @app.get("/v1/models")
    async def models(request: Request):
        requests.append({"models": True, "authorization": request.headers.get("authorization")})
        if request.headers.get("authorization") != "Bearer sk-test-1234567890":
            return JSONResponse({"error": {"message": "Invalid API key"}}, status_code=401)
        return {"object": "list", "data": [{"id": "small"}, {"id": "large"}]}

    @app.post("/v1/chat/completions")
    async def completions(request: Request):
        body = await request.json()
        requests.append(
            {
                "body": body,
                "authorization": request.headers.get("authorization"),
                "x-title": request.headers.get("x-title"),
            }
        )
        last = body["messages"][-1]
        content, tool_call = None, None
        if last["role"] == "tool":
            content = f"Got: {last['content']}"
        elif isinstance(last.get("content"), str) and last["content"].startswith("call "):
            name, _, args = last["content"][5:].partition(" ")
            tool_call = {
                "index": 0,
                "id": "call_1",
                "type": "function",
                "function": {"name": name, "arguments": args or "{}"},
            }
        else:
            content = f"Hi from {body['model']}"
        base = {"id": "cmpl-1", "object": "chat.completion.chunk", "created": 0, "model": body["model"]}

        def chunk(delta: dict[str, Any], finish: str | None = None) -> str:
            return (
                "data: "
                + json.dumps({**base, "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]})
                + "\n\n"
            )

        if not body.get("stream"):
            message = {"role": "assistant", "content": content}
            if tool_call:
                message["tool_calls"] = [{k: v for k, v in tool_call.items() if k != "index"}]
            return JSONResponse(
                {
                    **base,
                    "object": "chat.completion",
                    "choices": [
                        {
                            "index": 0,
                            "message": message,
                            "finish_reason": "tool_calls" if tool_call else "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
                }
            )

        def stream():
            yield chunk({"role": "assistant", "content": ""})
            if tool_call:
                yield chunk({"tool_calls": [tool_call]})
                yield chunk({}, "tool_calls")
            else:
                yield chunk({"reasoning": "Thinking "})
                yield chunk({"reasoning": "briefly."})
                for word in content.split(" "):
                    yield chunk({"content": word + " "})
                yield chunk({}, "stop")
            usage = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
            yield "data: " + json.dumps({**base, "choices": [], "usage": usage}) + "\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    return app, requests
