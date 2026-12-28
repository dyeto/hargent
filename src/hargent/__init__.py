"""Hargent: open-source agent harness."""

from hargent.app import Hargent
from hargent.auth.local import LocalLogin
from hargent.auth.oidc import OidcLogin
from hargent.domain.agent import Agent, ContextSpec, HumanInTheLoop, LangGraphAgent, LimitsSpec, Subagent
from hargent.domain.mcp import ApiKeySettings, McpServer, OAuthSettings, OboSettings
from hargent.domain.model_provider import ModelEntry, ModelPrice, ModelProviderConfig
from hargent.domain.usage import ChatSettings

__all__ = [
    "Agent",
    "ApiKeySettings",
    "ChatSettings",
    "ContextSpec",
    "Hargent",
    "HumanInTheLoop",
    "LangGraphAgent",
    "LimitsSpec",
    "LocalLogin",
    "McpServer",
    "Subagent",
    "ModelEntry",
    "ModelPrice",
    "ModelProviderConfig",
    "OAuthSettings",
    "OboSettings",
    "OidcLogin",
]
__version__ = "0.1.0.dev0"
