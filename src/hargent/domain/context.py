"""RunContext: LangGraph runtime context of one run (ARCHITECTURE 7.4)."""

from __future__ import annotations

from dataclasses import dataclass, field

from hargent.domain.models import Principal


@dataclass(frozen=True)
class RunContext:
    principal: Principal
    tenant_id: str
    thread_id: str
    run_id: str
    agent: str
    model: str
    allowed_tools: frozenset[str] | None = None  # None → every tool of the agent
    locale: str = "en"
    client_capabilities: frozenset[str] = field(default_factory=frozenset)
