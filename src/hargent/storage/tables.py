"""SQLAlchemy tables (one module for all aggregates)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, LargeBinary, String, Text, false, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from hargent.domain.ids import DEFAULT_TENANT, new_id, utcnow


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON, datetime: DateTime(timezone=True)}


class Record:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), default=DEFAULT_TENANT, index=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)


class User(Record, Base):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    roles: Mapped[list[Any]] = mapped_column(default=list)
    password_hash: Mapped[str | None] = mapped_column(String(300), default=None)
    disabled: Mapped[bool] = mapped_column(default=False)
    # A password set by an admin: the user chooses their own at the next sign-in.
    must_change_password: Mapped[bool] = mapped_column(default=False, server_default=false())


class UserIdentity(Record, Base):
    """A sign-in from an identity provider (OIDC `sub`) tied to a user."""

    __tablename__ = "user_identities"
    __table_args__ = (
        Index("uq_user_identities_method_subject", "tenant_id", "method", "subject", unique=True),
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(64))
    subject: Mapped[str] = mapped_column(String(255))


class Group(Record, Base):
    """Users grouped by hand by an admin, to give access to agents."""

    __tablename__ = "groups"
    __table_args__ = (Index("uq_groups_name", "tenant_id", "name", unique=True),)
    name: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text, default="")


class GroupMember(Record, Base):
    __tablename__ = "group_members"
    __table_args__ = (Index("uq_group_members", "group_id", "user_id", unique=True),)
    group_id: Mapped[str] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class AclEntry(Record, Base):
    """A user or group allowed to do something with a resource (`use` an agent). A resource with no
    entry for a permission is open to every user."""

    __tablename__ = "acl_entries"
    __table_args__ = (
        Index(
            "uq_acl_entries",
            "tenant_id",
            "resource_type",
            "resource_id",
            "permission",
            "principal_type",
            "principal_id",
            unique=True,
        ),
    )
    resource_type: Mapped[str] = mapped_column(String(32))
    resource_id: Mapped[str] = mapped_column(String(255))
    permission: Mapped[str] = mapped_column(String(32))
    principal_type: Mapped[str] = mapped_column(String(16))  # user | group
    principal_id: Mapped[str] = mapped_column(String(36), index=True)


class ShareLink(Record, Base):
    """A read-only copy of a chat, opened with its link (one per thread; updating keeps the link)."""

    __tablename__ = "share_links"
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), unique=True)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(64), unique=True)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)


class IdentityToken(Record, Base):
    """A user's identity provider tokens (sealed), kept for MCP servers used on their behalf."""

    __tablename__ = "identity_tokens"
    __table_args__ = (Index("uq_identity_tokens_user_method", "tenant_id", "user_id", "method", unique=True),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(64))
    secret: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class AuthSession(Record, Base):
    __tablename__ = "auth_sessions"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    login_method: Mapped[str] = mapped_column(String(64), default="local")
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)


class Thread(Record, Base):
    __tablename__ = "threads"
    agent_id: Mapped[str] = mapped_column(String(100))
    agent_version: Mapped[int] = mapped_column(default=1)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(300), default="New conversation")
    status: Mapped[str] = mapped_column(String(20), default="idle")
    model_override: Mapped[str | None] = mapped_column(String(200), default=None)
    last_seq: Mapped[int] = mapped_column(default=0)
    archived: Mapped[bool] = mapped_column(default=False)
    # "Allow for this thread": tool name → the version of its source when the user allowed it
    allowed_tools: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    # The schedule that started it (kept when the schedule is deleted, so the chat still shows it).
    schedule_id: Mapped[str | None] = mapped_column(String(36), default=None, index=True)


class Schedule(Record, Base):
    """A task an agent runs at set times for its owner. `name_key`: the lowercased name, unique per owner."""

    __tablename__ = "schedules"
    __table_args__ = (Index("uq_schedules_owner_name", "tenant_id", "owner_id", "name_key", unique=True),)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    name_key: Mapped[str] = mapped_column(String(100))
    agent: Mapped[str] = mapped_column(String(100))
    model: Mapped[str | None] = mapped_column(String(200), default=None)
    task: Mapped[str] = mapped_column(Text)
    cron: Mapped[str] = mapped_column(String(100))
    timezone: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="active")
    paused_reason: Mapped[str | None] = mapped_column(Text, default=None)
    last_run_at: Mapped[datetime | None] = mapped_column(default=None)
    next_run_at: Mapped[datetime | None] = mapped_column(default=None)


class ScheduleRun(Record, Base):
    """One time of a schedule; one `pending` row per schedule (its next time)."""

    __tablename__ = "schedule_runs"
    __table_args__ = (
        Index("ix_schedule_runs_status_time", "status", "scheduled_for"),
        Index(
            "uq_schedule_runs_pending",
            "schedule_id",
            unique=True,
            sqlite_where=text("status = 'pending'"),
            postgresql_where=text("status = 'pending'"),
        ),
    )
    schedule_id: Mapped[str] = mapped_column(ForeignKey("schedules.id", ondelete="CASCADE"), index=True)
    scheduled_for: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(20), default="pending")
    thread_id: Mapped[str | None] = mapped_column(String(36), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)


ACTIVE_RUN_STATUSES = ("pending", "running")


class Run(Record, Base):
    __tablename__ = "runs"
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)
    agent_version: Mapped[int] = mapped_column(default=1)
    model: Mapped[str | None] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    input: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    resume: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    parent_run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    source: Mapped[str] = mapped_column(String(20), default="user")
    error: Mapped[str | None] = mapped_column(Text, default=None)
    started_at: Mapped[datetime | None] = mapped_column(default=None)
    ended_at: Mapped[datetime | None] = mapped_column(default=None)
    # Worker executor: the worker running it, until when its claim holds, how many times it was claimed, and
    # when a user asked to cancel it.
    claimed_by: Mapped[str | None] = mapped_column(String(100), default=None)
    lease_expires_at: Mapped[datetime | None] = mapped_column(default=None)
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    cancel_requested_at: Mapped[datetime | None] = mapped_column(default=None)
    # W3C traceparent of the turn's first root span: the run's parts and resumes continue that trace.
    trace_context: Mapped[str | None] = mapped_column(String(100), default=None)

    __table_args__ = (
        Index("ix_runs_status_lease", "status", "lease_expires_at"),
        # One active run per thread.
        Index(
            "uq_runs_active_per_thread",
            "thread_id",
            unique=True,
            sqlite_where=text("status IN ('pending','running')"),
            postgresql_where=text("status IN ('pending','running')"),
        ),
    )


class RunUsage(Record, Base):
    """Token counts and cost of one run's calls to one model."""

    __tablename__ = "run_usage"
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[str] = mapped_column(String(36), index=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    agent_id: Mapped[str] = mapped_column(String(100), index=True)
    model: Mapped[str] = mapped_column(String(200), index=True)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cache_read_tokens: Mapped[int] = mapped_column(default=0)
    cache_write_tokens: Mapped[int] = mapped_column(default=0)
    reasoning_tokens: Mapped[int] = mapped_column(default=0)
    cost: Mapped[float | None] = mapped_column(Float, default=None)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    run_id: Mapped[str | None] = mapped_column(String(36), default=None)
    seq: Mapped[int]
    type: Mapped[str] = mapped_column(String(64))
    ns: Mapped[list[Any]] = mapped_column(default=list)
    data: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (Index("uq_events_thread_seq", "thread_id", "seq", unique=True),)


class InboxItem(Record, Base):
    __tablename__ = "inbox_items"
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)
    run_id: Mapped[str] = mapped_column(String(36), index=True)
    interrupt_id: Mapped[str] = mapped_column(String(64))
    action_index: Mapped[int] = mapped_column(default=0)
    kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)
    allowed_decisions: Mapped[list[Any]] = mapped_column(default=list)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    response: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    responded_by: Mapped[str | None] = mapped_column(String(36), default=None)
    expires_at: Mapped[datetime | None] = mapped_column(default=None, index=True)


class Feedback(Record, Base):
    """One rating per user and message."""

    __tablename__ = "feedback"
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)
    message_id: Mapped[str] = mapped_column(String(100))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    rating: Mapped[str] = mapped_column(String(10))  # up | down
    comment: Mapped[str] = mapped_column(Text, default="")

    __table_args__ = (Index("uq_feedback_message_user", "thread_id", "message_id", "user_id", unique=True),)


class AgentRecord(Record, Base):
    """An agent created in the admin console; its spec lives in `agent_versions`."""

    __tablename__ = "agents"
    name: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    starters: Mapped[list[Any]] = mapped_column(default=list)
    version: Mapped[int] = mapped_column(default=1)  # latest published version
    enabled: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[str | None] = mapped_column(String(36), default=None)

    __table_args__ = (Index("uq_agents_tenant_name", "tenant_id", "name", unique=True),)


class AgentVersionRecord(Record, Base):
    __tablename__ = "agent_versions"
    agent_id: Mapped[str] = mapped_column(ForeignKey("agents.id", ondelete="CASCADE"))
    version: Mapped[int]
    spec: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_by: Mapped[str | None] = mapped_column(String(36), default=None)

    __table_args__ = (Index("uq_agent_versions_agent_version", "agent_id", "version", unique=True),)


class McpServerRecord(Record, Base):
    """An MCP server added in the admin console (http or sse)."""

    __tablename__ = "mcp_servers"
    name: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(200), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    transport: Mapped[str] = mapped_column(String(10), default="http")
    url: Mapped[str] = mapped_column(Text)
    headers: Mapped[str | None] = mapped_column(Text, default=None)  # sealed JSON object
    auth_type: Mapped[str] = mapped_column(String(16), default="none")
    oauth: Mapped[str | None] = mapped_column(Text, default=None)  # sealed JSON object
    api_key: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    obo: Mapped[dict[str, Any] | None] = mapped_column(default=None)
    approval: Mapped[list[Any] | None] = mapped_column(default=None)
    timeout_s: Mapped[float] = mapped_column(Float, default=30.0)
    version: Mapped[int] = mapped_column(default=1)
    plugin_id: Mapped[str | None] = mapped_column(String(36), default=None, index=True)
    enabled: Mapped[bool] = mapped_column(default=True)

    __table_args__ = (Index("uq_mcp_servers_tenant_name", "tenant_id", "name", unique=True),)


class PluginRecord(Record, Base):
    """An installed plugin; its MCP servers and skills point to it with `plugin_id`."""

    __tablename__ = "plugins"
    __table_args__ = (Index("uq_plugins_tenant_name", "tenant_id", "name", unique=True),)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    release: Mapped[str] = mapped_column(String(100), default="")  # the plugin's version
    catalog: Mapped[str] = mapped_column(String(200), default="")
    manifest: Mapped[dict[str, Any]] = mapped_column(default=dict)  # servers, skills, unused parts
    values: Mapped[str | None] = mapped_column(Text, default=None)  # sealed JSON: values filled in
    enabled: Mapped[bool] = mapped_column(default=True)
    version: Mapped[int] = mapped_column(default=1)


class AgentAdditionRecord(Record, Base):
    """MCP servers and skills an admin gave an agent declared in code or `hargent.yaml`."""

    __tablename__ = "agent_additions"
    __table_args__ = (Index("uq_agent_additions_tenant_name", "tenant_id", "name", unique=True),)
    name: Mapped[str] = mapped_column(String(64))  # the agent's name
    mcp: Mapped[list[Any]] = mapped_column(default=list)  # McpToolsRef
    skills: Mapped[list[Any]] = mapped_column(default=list)  # SkillRef
    version: Mapped[int] = mapped_column(default=1)


class SkillRecord(Record, Base):
    """A skill added in the admin console (editor, zip upload, Git import) or by a plugin."""

    __tablename__ = "skills"
    __table_args__ = (Index("uq_skills_tenant_name", "tenant_id", "name", unique=True),)
    name: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(16))  # editor | upload | git | plugin
    source_ref: Mapped[dict[str, Any] | None] = mapped_column(default=None)  # repo, ref, path, sha
    git_token: Mapped[str | None] = mapped_column(Text, default=None)  # sealed; for private repositories
    plugin_id: Mapped[str | None] = mapped_column(String(36), default=None, index=True)
    model_invocable: Mapped[bool] = mapped_column(default=True)
    user_invocable: Mapped[bool] = mapped_column(default=True)
    enabled: Mapped[bool] = mapped_column(default=True)
    version: Mapped[int] = mapped_column(default=1)
    # Git skills: synced every hour or day (None: only with Sync); the last attempt and its error.
    sync_interval: Mapped[str | None] = mapped_column(String(16), default=None)
    last_synced_at: Mapped[datetime | None] = mapped_column(default=None)
    last_sync_error: Mapped[str | None] = mapped_column(Text, default=None)


class SkillFileRecord(Record, Base):
    """A file of a skill (`SKILL.md` included)."""

    __tablename__ = "skill_files"
    __table_args__ = (Index("uq_skill_files_skill_path", "skill_id", "path", unique=True),)
    skill_id: Mapped[str] = mapped_column(ForeignKey("skills.id", ondelete="CASCADE"), index=True)
    path: Mapped[str] = mapped_column(String(500))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    mime_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream")
    is_binary: Mapped[bool] = mapped_column(default=False)


class McpCredential(Record, Base):
    """A user's own connection to a per-user MCP server: OAuth tokens or an API key."""

    __tablename__ = "mcp_credentials"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    server: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))  # oauth | api_key
    secret: Mapped[str] = mapped_column(Text)  # sealed JSON object
    expires_at: Mapped[datetime | None] = mapped_column(default=None)
    last_used_at: Mapped[datetime | None] = mapped_column(default=None)

    __table_args__ = (Index("uq_mcp_credentials_user_server", "tenant_id", "user_id", "server", unique=True),)


class OAuthFlow(Record, Base):
    """A sign-in in progress, from the authorization request to the callback."""

    __tablename__ = "oauth_flows"
    state: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    server: Mapped[str] = mapped_column(String(64))
    secret: Mapped[str] = mapped_column(Text)  # sealed JSON: PKCE verifier, client, token endpoint
    expires_at: Mapped[datetime]


class McpToolList(Record, Base):
    """The last tool list of an MCP server, for the settings it was listed with (`fingerprint`)."""

    __tablename__ = "mcp_tool_lists"
    server: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    tools: Mapped[list[Any]] = mapped_column(JSON, default=list)
    instructions: Mapped[str] = mapped_column(Text, default="")  # what the server said about itself
    listed_at: Mapped[datetime] = mapped_column(default=utcnow)

    __table_args__ = (Index("uq_mcp_tool_lists_server", "tenant_id", "server", unique=True),)


class McpOAuthClient(Record, Base):
    """Hargent's client registration with a server's authorization server, shared by all users."""

    __tablename__ = "mcp_oauth_clients"
    server: Mapped[str] = mapped_column(String(64))
    secret: Mapped[str] = mapped_column(Text)  # sealed JSON object

    __table_args__ = (Index("uq_mcp_oauth_clients_server", "tenant_id", "server", unique=True),)


class ModelProviderRecord(Record, Base):
    """A model provider added in the admin console."""

    __tablename__ = "model_providers"
    name: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(32), default="openai_compatible")
    base_url: Mapped[str | None] = mapped_column(Text, default=None)
    api_key: Mapped[str | None] = mapped_column(Text, default=None)  # sealed
    headers: Mapped[str | None] = mapped_column(Text, default=None)  # sealed JSON object
    models: Mapped[list[Any]] = mapped_column(default=list)  # [{key, title}]
    version: Mapped[int] = mapped_column(default=1)

    __table_args__ = (Index("uq_model_providers_tenant_name", "tenant_id", "name", unique=True),)


class SystemValue(Base):
    """Values every process shares: the first-run setup token (sealed), the configuration version."""

    __tablename__ = "system_values"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
