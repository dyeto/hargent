"""MCP server definitions."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from hargent.domain.ids import as_utc

if TYPE_CHECKING:
    from hargent.net import AddressGuard


class ConnectionScope(BaseModel):
    """Pool key part: shared app connection, or one connection per user."""

    kind: Literal["app", "user"] = "app"
    user_id: str | None = None


class OAuthSettings(BaseModel):
    """Sign-in with OAuth. Without `client_id`, Hargent registers itself with the server's
    authorization server (dynamic client registration)."""

    model_config = ConfigDict(extra="forbid")

    client_id: str | None = None
    client_secret: str | None = None
    scopes: list[str] = Field(default_factory=list)


class ApiKeySettings(BaseModel):
    """A personal API key: sent in `header`, after `scheme` and a space when `scheme` is set.
    `help_url`: where users get a key."""

    model_config = ConfigDict(extra="forbid")

    header: str = Field(default="Authorization", min_length=1)
    scheme: str = "Bearer"
    help_url: str = ""


class OboSettings(BaseModel):
    """On behalf of the signed-in user: Hargent exchanges the token the user's identity provider gave at
    sign-in for one meant for this server (OAuth token exchange, RFC 8693). `audience`: the server, as
    the identity provider names it; `scopes`: asked for in the exchange."""

    model_config = ConfigDict(extra="forbid")

    audience: str = ""
    scopes: list[str] = Field(default_factory=list)


class McpServer(BaseModel):
    """An MCP server. `http` (streamable HTTP) and `sse` connect to `url`; `stdio` starts `command`
    as a child process of the server and talks over its standard input and output.

    `auth_type`: `none`, one connection for everyone (with `headers`, if any); `oauth`, each user
    signs in with their own account; `api_key`, each user enters their own key; `obo`, each user's
    connection uses the account they signed in to Hargent with (single sign-on)."""

    name: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$", max_length=64)
    transport: Literal["http", "sse", "stdio"] = "http"
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] | None = None  # stdio: variables for the child process (default: inherit)
    cwd: str | None = None
    title: str = ""
    description: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    auth_type: Literal["none", "oauth", "api_key", "obo"] = "none"
    oauth: OAuthSettings = Field(default_factory=OAuthSettings)
    api_key: ApiKeySettings = Field(default_factory=ApiKeySettings)
    obo: OboSettings = Field(default_factory=OboSettings)
    # Tools that ask for approval when an agent's `mcp_tools(...)` sets no `approval`: tool names,
    # globs or tags; None → the policy default (`@write`, `@destructive`).
    approval: list[str] | None = None
    timeout_s: float = 30.0
    sse_read_timeout_s: float = 300.0
    version: int = 1
    # Servers added in the admin console (or by a plugin): every connection's address is checked.
    _guard: AddressGuard | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _endpoint(self) -> McpServer:
        if self.transport == "stdio":
            if not self.command:
                raise ValueError(f"MCP server '{self.name}': transport stdio needs `command`")
        elif not self.url:
            raise ValueError(f"MCP server '{self.name}': transport {self.transport} needs `url`")
        if self.transport == "stdio" and self.auth_type != "none":
            raise ValueError(f"MCP server '{self.name}': per-user sign-in needs transport http or sse")
        return self

    @property
    def id(self) -> str:
        return self.name

    @property
    def address_guard(self) -> AddressGuard | None:
        return self._guard

    def guarded(self, guard: AddressGuard | None) -> McpServer:
        """This server, with `guard` checking the addresses it connects to."""
        self._guard = guard
        return self

    @property
    def scope_kind(self) -> Literal["app", "user"]:
        """`user` when each user connects with their own account or key."""
        return "app" if self.auth_type == "none" else "user"


class McpToolSchema(BaseModel):
    """One entry of the McpToolCatalog."""

    server: str
    name: str
    title: str = ""
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}})
    annotations: dict[str, Any] = Field(default_factory=dict)

    @property
    def tags(self) -> list[str]:
        """Tags from MCP annotations; MCP defaults: readOnlyHint=false, destructiveHint=true."""
        if self.annotations.get("readOnlyHint", False):
            return ["@read_only"]
        tags = ["@write"]
        if self.annotations.get("destructiveHint", True):
            tags.append("@destructive")
        return tags


class StoredToolList(BaseModel):
    """An MCP server's last tool list, listed with the settings whose `fingerprint` it carries."""

    server: str
    fingerprint: str
    tools: list[McpToolSchema]
    instructions: str = ""  # the `instructions` the server sent when it connected
    listed_at: Annotated[datetime, AfterValidator(as_utc)]
