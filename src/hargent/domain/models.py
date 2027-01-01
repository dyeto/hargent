"""Domain records exchanged between layers (storage-agnostic)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from hargent.domain.ids import as_utc

ThreadStatus = Literal["idle", "busy", "interrupted", "error"]
RunStatus = Literal["pending", "running", "interrupted", "completed", "failed", "cancelled"]
InboxKind = Literal["tool_approval", "question", "client_tool", "mcp_auth", "custom"]
InboxStatus = Literal["pending", "resolved", "cancelled", "expired"]


class DomainModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Principal(DomainModel):
    id: str
    tenant_id: str
    kind: Literal["user", "service", "api_key"] = "user"
    roles: list[str] = Field(default_factory=list)
    groups: list[str] = Field(default_factory=list)
    claims: dict[str, Any] = Field(default_factory=dict)  # email, name, IdP claims

    @property
    def is_admin(self) -> bool:
        return "admin" in self.roles


class Group(DomainModel):
    id: str
    tenant_id: str
    name: str
    description: str = ""
    member_ids: list[str] = Field(default_factory=list)
    created_at: datetime


class ShareLink(DomainModel):
    id: str
    tenant_id: str
    thread_id: str
    owner_id: str
    token: str
    snapshot: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class User(DomainModel):
    id: str
    tenant_id: str
    email: str
    name: str
    roles: list[str]
    password_hash: str | None = None
    disabled: bool = False
    must_change_password: bool = False
    created_at: datetime | None = None

    def to_principal(self, groups: list[str] | None = None) -> Principal:
        claims: dict[str, Any] = {"email": self.email, "name": self.name}
        if self.must_change_password:
            claims["must_change_password"] = True
        return Principal(
            id=self.id, tenant_id=self.tenant_id, roles=self.roles, groups=groups or [], claims=claims
        )


class AuthSession(DomainModel):
    id: str
    user_id: str
    token_hash: str
    login_method: str
    expires_at: datetime
    revoked_at: datetime | None = None


class Thread(DomainModel):
    id: str
    tenant_id: str
    agent_id: str
    agent_version: int
    owner_id: str
    title: str
    status: ThreadStatus
    model_override: str | None = None
    last_seq: int
    archived: bool
    allowed_tools: dict[str, str] = Field(default_factory=dict)
    schedule_id: str | None = None  # the schedule that started it
    created_at: datetime
    updated_at: datetime


UtcDatetime = Annotated[datetime, AfterValidator(as_utc)]
ScheduleStatus = Literal["active", "paused"]
ScheduleRunStatus = Literal["pending", "triggered", "skipped", "failed"]


class Schedule(DomainModel):
    """A task an agent runs at set times for its owner; each time starts a new chat."""

    id: str
    tenant_id: str
    owner_id: str
    name: str
    agent: str
    model: str | None = None  # one of the agent's `allowed_models`; None: its default model
    task: str
    cron: str
    timezone: str
    status: ScheduleStatus = "active"
    paused_reason: str | None = None
    last_run_at: UtcDatetime | None = None
    next_run_at: UtcDatetime | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ScheduleRun(DomainModel):
    """One time of a schedule: `pending` until due, then `triggered` (its chat), `skipped` or `failed`."""

    id: str
    schedule_id: str
    scheduled_for: UtcDatetime
    status: ScheduleRunStatus
    thread_id: str | None = None
    error: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class Run(DomainModel):
    id: str
    tenant_id: str
    thread_id: str
    agent_version: int
    model: str | None = None
    status: RunStatus
    input: dict[str, Any] | None = None
    resume: dict[str, Any] | None = None
    parent_run_id: str | None = None
    source: str = "user"
    error: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    ended_at: datetime | None = None
    claimed_by: str | None = None
    lease_expires_at: datetime | None = None
    attempts: int = 0
    cancel_requested_at: datetime | None = None
    trace_context: str | None = None  # W3C traceparent of the turn's trace (telemetry)


class Event(DomainModel):
    """Envelope of every streamed event.

    Durable events carry their own `seq`. Delta events (token streaming) reuse the `seq`
    of the last durable event and add a `sub` index; they are not stored in the database.
    """

    id: str
    thread_id: str
    run_id: str | None = None
    seq: int
    sub: int = 0
    type: str
    ns: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    ts: datetime

    @property
    def cursor(self) -> str:
        return f"{self.seq}.{self.sub}" if self.sub else str(self.seq)


class InboxItem(DomainModel):
    id: str
    tenant_id: str
    thread_id: str
    run_id: str
    interrupt_id: str
    action_index: int
    kind: InboxKind
    payload: dict[str, Any]
    allowed_decisions: list[str]
    status: InboxStatus
    response: dict[str, Any] | None = None
    responded_by: str | None = None
    expires_at: datetime | None = None
    created_at: datetime


class ExternalIdentity(DomainModel):
    """What a LoginMethod returns after a successful login."""

    method: str
    subject: str
    email: str
    name: str = ""
    email_verified: bool = False  # the identity provider checked that the user owns the email
    claims: dict[str, Any] = Field(default_factory=dict)


# --- resources created in the admin console (secrets stay sealed at this level) ----------------


class StoredAgent(DomainModel):
    id: str
    name: str
    title: str
    description: str
    starters: list[str]
    version: int  # latest published version
    enabled: bool
    updated_at: datetime


class StoredMcpServer(DomainModel):
    name: str
    title: str
    description: str
    transport: str
    url: str
    headers: str | None = None  # sealed JSON object
    auth_type: str = "none"
    oauth: str | None = None  # sealed JSON object
    api_key: dict[str, Any] | None = None
    obo: dict[str, Any] | None = None
    approval: list[str] | None = None
    timeout_s: float
    version: int
    updated_at: datetime
    plugin_id: str | None = None
    enabled: bool = True


class StoredPlugin(DomainModel):
    id: str
    name: str
    description: str = ""
    release: str = ""
    catalog: str = ""
    manifest: dict[str, Any]
    values: str | None = None  # sealed JSON
    enabled: bool = True
    version: int
    updated_at: datetime


class StoredAgentAdditions(DomainModel):
    """MCP servers and skills an admin gave an agent declared in code or `hargent.yaml`."""

    name: str
    mcp: list[dict[str, Any]] = []
    skills: list[dict[str, Any]] = []
    version: int


class IdentityToken(DomainModel):
    """The tokens a user's identity provider gave at sign-in (`secret`: sealed JSON), kept for MCP
    servers used on behalf of the user."""

    user_id: str
    method: str
    secret: str
    expires_at: datetime | None = None
    updated_at: datetime


class StoredCredential(DomainModel):
    """A user's connection to a per-user MCP server; `secret` is sealed."""

    user_id: str
    server: str
    kind: str
    secret: str
    expires_at: datetime | None = None
    last_used_at: datetime | None = None
    created_at: datetime


class StoredOAuthFlow(DomainModel):
    state: str
    user_id: str
    server: str
    secret: str  # sealed
    expires_at: datetime


class StoredModelProvider(DomainModel):
    name: str
    type: str
    base_url: str | None = None
    api_key: str | None = None  # sealed
    headers: str | None = None  # sealed JSON object
    models: list[dict[str, Any]]
    version: int
    updated_at: datetime
