"""Response models and shared error documentation for the OpenAPI/Swagger reference.

Response models ignore undocumented fields, so a field only leaves the API if it is declared (and therefore visible
in the reference). Optional fields that are absent in the data stay absent: routes that need that use
`response_model_exclude_unset`/`exclude_none`.
"""
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Out(BaseModel):
    model_config = ConfigDict(extra="ignore")  # undocumented fields can never leak into a response


class ErrorOut(Out):
    detail: str | dict = Field(description="Human-readable message, or an object for structured conflicts "
                                          "(for example `{\"needs_confirmation\": true}`).",
                               examples=["invalid email or password"])


ERROR_TEXT = {
    400: "Rejected input, or a credential-store problem (message is safe to display).",
    401: "Missing, invalid, expired or revoked access token (or wrong credentials on login).",
    403: "The signed-in user is not allowed to do this (admin role required, or registration closed).",
    404: "The requested object does not exist.",
    409: "Conflict, or a write action that needs `confirm: true` (see the `detail` object).",
    429: "Too many failed sign-in attempts for this account; retry after 15 minutes.",
    501: "The connected MCP server lacks a capability this needs (for example no tool to identify the signed-in user, or no cursor to page older messages).",
    502: "An upstream service failed (MCP server, LLM provider or credential store).",
    503: "A required setting is not configured (for example the LLM API key), or an upstream service has paused our requests for a moment (for example Webex's gateway).",
}


def errors(*codes: int) -> dict:
    """`responses=` entries for the given status codes (422 is added automatically by FastAPI)."""
    return {c: {"model": ErrorOut, "description": ERROR_TEXT[c]} for c in codes if c != 422}


AUTHED = errors(401)
ADMIN_ONLY = errors(401, 403)


# ---- auth / users ----------------------------------------------------------------
class UserOut(Out):
    id: str
    email: str
    display_name: str = ""
    role: str = Field(description="`admin` or `user`.", examples=["admin"])
    is_active: bool
    auth_provider: str = Field(description="`local` today; the SSO provider id later.", examples=["local"])
    created_at: str
    last_login_at: str | None = None
    preferences: dict = Field(default_factory=dict, description="The user's own interface choices, for example `{\"theme\": \"dark\"}` "
                                                              "(`theme` is `light`, `dark` or `system`).")


class TokenPair(Out):
    access_token: str = Field(description="Short-lived JWT. Send as `Authorization: Bearer <token>`.")
    refresh_token: str = Field(description="Session JWT, exchange it at `/api/auth/refresh` or `/api/auth/extend`.")
    token_type: str = "bearer"
    expires_in: int = Field(description="Access-token lifetime in seconds.", examples=[900])
    refresh_expires_in: int = Field(description="Session lifetime in seconds.", examples=[28800])
    session_warning_seconds: int = Field(description="Warn the user this long before the session ends.", examples=[300])
    user: UserOut


class AccessToken(Out):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class ProviderOut(Out):
    id: str = Field(examples=["local"])
    label: str = Field(examples=["Email & password"])


class AuthConfig(Out):
    registration_open: bool = Field(description="True for the very first account, or when an admin enabled self-registration.")
    first_user: bool = Field(description="True when no account exists yet (the next registrant becomes admin).")
    session_warning_seconds: int
    providers: list[ProviderOut] = Field(description="Sign-in methods. SSO providers will be listed here.")
    remi_enabled: bool = Field(True, description="Whether the Remi voice assistant is switched on (Admin, General). It is a harmless feature flag, so it is public.")


# ---- plugins / tools ---------------------------------------------------------------
class MenuItemOut(Out):
    label: str
    page: str
    icon: str = ""


class PluginOut(Out):
    id: str = Field(examples=["webex"])
    name: str = Field(examples=["Webex"])
    icon: str = ""
    enabled: bool
    source: str = Field(description="`seed`, `catalog` or `custom`.")
    adapter: str | None = Field(None, description="Integration package that provides rich pages, if any.")
    config: dict = Field(description="MCP connection settings without secrets. Empty for non-admins.")
    secret_names: list[str] = Field(description="Names of stored secrets (never values). Empty for non-admins.")
    status: str = Field(description="`ready`, `connecting`, `error`, `needs_auth`, `needs_config`, `disabled` or `disconnected`.")
    error: str | None = None
    tool_count: int
    menu: list[MenuItemOut] = Field(description="Side-menu entries this plugin contributes.")


class CatalogEntry(Out):
    id: str = Field(examples=["github"])
    name: str
    icon: str = ""
    adapter: str | None = None
    description: str = ""
    config: dict = Field(description="Template for the MCP connection settings (use `${SECRET}` placeholders).")
    secrets: list[str] = Field(description="Secret names the user has to provide.")


class PluginTestTool(Out):
    name: str
    description: str = ""


class PluginTestOut(Out):
    status: str = Field(description="`ready` when the connection and tool discovery worked.")
    error: str | None = None
    tools: list[PluginTestTool]


class ToolInfo(Out):
    name: str
    description: str = ""
    input_schema: dict | None = Field(None, description="JSON Schema of the tool arguments.")
    read_only: bool
    destructive: bool
    enabled: bool | None = Field(None, description="Admin override: false hides the tool from chat and the Tools page.")
    confirm: bool | None = Field(None, description="Admin override: require confirmation before running.")


class ToolCallOut(Out):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)
    is_error: bool
    text: str = Field(description="Raw text returned by the tool.")
    json_: Any = Field(None, alias="json", description="`text` parsed as JSON when possible, otherwise null.")


class OkOut(Out):
    ok: bool = True


class UrlOut(Out):
    url: str = Field(description="Authorization URL to open in the browser.")


# ---- settings / credential store ---------------------------------------------------
class SettingOut(Out):
    key: str
    label: str
    type: str = Field(description="`str`, `int`, `float` or `bool`.")
    secret: bool
    help: str = ""
    value: Any = Field(None, description="Current value. Always null for secret settings.")
    has_value: bool = Field(description="For secret settings: whether a value is set.")
    source: str = Field(description="`ui` when saved in the UI, otherwise `env/default`.")


class LlmTestOut(Out):
    ok: bool
    reply: str


class StoreFieldOut(Out):
    name: str
    label: str
    kind: str = Field(description="`text`, `bool` or `select`.")
    secret: bool
    required: bool
    default: str = ""
    help: str = ""
    options: list[str] = []
    env: str = Field("", description="Environment variable that supplies the value when nothing is saved.")


class StoreOut(Out):
    id: str = Field(examples=["vault"])
    label: str
    description: str
    builtin: bool
    fields: list[StoreFieldOut]


class HealthOut(Out):
    ok: bool
    error: str | None = None


class StoreStateOut(Out):
    active: str = Field(description="Id of the active credential store.", examples=["vault"])
    config: dict = Field(description="Non-secret settings of the active store.")
    secrets_set: list[str] = Field(description="Which secret fields are set (names only).")
    stores: list[StoreOut] = Field(description="Every installed credential-store adapter and the fields it needs.")
    health: HealthOut = Field(description="Result of writing, reading back and deleting a probe in the active store.")
    refs: int = Field(description="Number of credential sets currently stored.")


class SwitchOut(Out):
    active: str
    moved: int = Field(description="Credential sets copied (and verified) into the new store.")
    removed_from_old: bool


# ---- chat / system -----------------------------------------------------------------
class ChatOut(Out):
    status: str = Field(description="`done`, or `needs_confirmation` when write actions are waiting for approval.")
    messages: list[dict] = Field(description="Full history to send back on the next call.")
    text: str | None = Field(None, description="Final assistant text when `status` is `done`.")
    pending: list[dict] | None = Field(None, description="Write actions awaiting approval: `{plugin, tool, args}`.")


class HealthzOut(Out):
    ok: bool
    plugins: dict[str, str] = Field(description="Plugin id to status.")
