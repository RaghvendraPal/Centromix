"""The common MCP model: one typed description that can plug in ANY MCP server.

Used by the catalog, the "add custom MCP" form, import/export and the API, so every
MCP (Webex, Jira, GitHub, SonarQube, Email, Circuit, ...) is validated identically.
Add or remove one and the side menu follows (menu = f(enabled plugins), see registry).
"""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OAuthConfig(BaseModel):
    type: Literal["oauth2"] = "oauth2"
    authorize_url: str
    token_url: str
    client_id: str = ""
    registration_url: str = ""  # RFC 7591 dynamic client registration (no Client ID needed)
    registered_redirect: str = ""  # the redirect URI the dynamically registered client_id belongs to
    scopes: list[str] = Field(default_factory=list)


class MCPServerConfig(BaseModel):
    model_config = ConfigDict(extra="allow")  # integration-specific keys, e.g. tool_map

    transport: Literal["streamable_http", "sse", "stdio"] = "streamable_http"
    url: str = ""  # http/sse
    command: str = ""  # stdio
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)  # values may use ${SECRET}
    headers: dict[str, str] = Field(default_factory=dict)  # values may use ${SECRET}
    auth: OAuthConfig | None = None
    tool_map: dict[str, str] = Field(default_factory=dict)  # pin tool names for an adapter

    @model_validator(mode="after")
    def _check(self):
        if self.transport == "stdio" and not self.command:
            raise ValueError("command is required for stdio transport")
        if (self.model_extra or {}).get("model_data", "mask") not in ("mask", "strict", "withhold"):
            raise ValueError("model_data must be mask, strict or withhold")
        return self
