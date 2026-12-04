import html
import logging
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from ..core.runtime_settings import rt
from ..core import cache, oauth
from ..core import auth as core_auth
from ..core.auth import get_current_user, require_admin
from ..core.models import User
from ..core.mcp_model import MCPServerConfig
from ..core.registry import load_catalog, validate_config
from .schemas import (ADMIN_ONLY, AUTHED, CatalogEntry, OkOut, PluginOut, PluginTestOut, ToolCallOut, ToolInfo, UrlOut,
                      errors)

log = logging.getLogger(__name__)
# RFC 6749 error codes. Only these are ever passed on to the UI (never the provider's free-text description).
OAUTH_ERRORS = {"invalid_request", "unauthorized_client", "access_denied", "unsupported_response_type", "invalid_scope",
                "server_error", "temporarily_unavailable"}

router = APIRouter(tags=["plugins"], dependencies=[Depends(get_current_user)], responses=AUTHED)
public = APIRouter(tags=["oauth"])  # OAuth callback: a browser redirect from the provider, authenticated by single-use state
ADMIN = [Depends(require_admin)]


class PluginIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"name": "GitHub", "icon": "github", "config": {"transport": "streamable_http", "url": "https://api.githubcopilot.com/mcp/", "headers": {"Authorization": "Bearer ${GITHUB_TOKEN}"}}, "secrets": {"GITHUB_TOKEN": "<token>"}}]})
    id: str | None = None
    name: str
    icon: str | None = None
    adapter: str | None = None
    enabled: bool = True
    source: str = "custom"
    config: MCPServerConfig
    secrets: dict[str, str] = Field(default_factory=dict)  # write-only


class PluginUpdate(BaseModel):
    name: str | None = None
    icon: str | None = None
    adapter: str | None = None
    config: MCPServerConfig | None = None
    secrets: dict[str, str] | None = None
    tool_overrides: dict | None = None


class ToolCall(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"args": {"query": "is:open assignee:@me"}, "confirm": False}]})
    args: dict = Field(default_factory=dict)
    confirm: bool = False  # required for anything not known to be read-only


def _reg(request: Request):
    return request.app.state.registry


@router.get("/catalog", dependencies=ADMIN, response_model=list[CatalogEntry], responses=ADMIN_ONLY, summary="MCP catalog",
            description="**Admin.** Built-in templates (Webex, Jira, GitHub, SonarQube, ...) that pre-fill the *Add MCP* form.")
def catalog():
    return load_catalog()


@router.get("/plugins", response_model=list[PluginOut], summary="List integrations",
            description="Every plugged-in MCP with its status and the side-menu entries it contributes. The UI builds "
                        "its menu from this. Non-admins get `config` and `secret_names` blanked out.")
def list_plugins(request: Request, user: User = Depends(get_current_user)):
    reg = _reg(request)
    infos = [reg.info(r) for r in reg.list_all()]
    if user.role != "admin":  # config / secret names are admin-only details
        infos = [{**i, "config": {}, "secret_names": []} for i in infos]
    return infos


@router.post("/plugins", status_code=201, dependencies=ADMIN, response_model=PluginOut,
             responses={**ADMIN_ONLY, **errors(409)}, summary="Add an MCP",
             description="**Admin.** Registers an MCP server and connects it immediately (no restart). Secrets are written "
                         "to the active credential store and never returned. `stdio` transport is rejected unless enabled "
                         "in settings; link-local addresses are rejected.")
async def create_plugin(body: PluginIn, request: Request):
    reg = _reg(request)
    return reg.info(await reg.create(body.model_dump()))


@router.put("/plugins/{plugin_id}", dependencies=ADMIN, response_model=PluginOut,
            responses={**ADMIN_ONLY, **errors(404)}, summary="Edit an MCP",
            description="**Admin.** Update name, config or secrets. A blank secret value keeps the stored one. "
                        "The plugin reconnects with the new settings.")
async def update_plugin(plugin_id: str, body: PluginUpdate, request: Request):
    reg = _reg(request)
    return reg.info(await reg.update(plugin_id, body.model_dump()))


@router.delete("/plugins/{plugin_id}", status_code=204, dependencies=ADMIN, responses=ADMIN_ONLY,
               summary="Remove an MCP",
               description="**Admin.** Disconnects the MCP, removes it from the menu and deletes its credentials from the credential store.")
async def delete_plugin(plugin_id: str, request: Request):
    await _reg(request).delete(plugin_id)


@router.post("/plugins/{plugin_id}/enable", dependencies=ADMIN, response_model=PluginOut,
             responses={**ADMIN_ONLY, **errors(404)}, summary="Enable an MCP",
             description="**Admin.** Connects the MCP and shows it in the side menu.")
async def enable(plugin_id: str, request: Request):
    reg = _reg(request)
    return reg.info(await reg.set_enabled(plugin_id, True))


@router.post("/plugins/{plugin_id}/disable", dependencies=ADMIN, response_model=PluginOut,
             responses={**ADMIN_ONLY, **errors(404)}, summary="Disable an MCP",
             description="**Admin.** Disconnects the MCP and removes it from the side menu. Its settings and credentials are kept.")
async def disable(plugin_id: str, request: Request):
    reg = _reg(request)
    return reg.info(await reg.set_enabled(plugin_id, False))


@router.post("/plugins/{plugin_id}/reconnect", dependencies=ADMIN, response_model=PluginOut,
             responses={**ADMIN_ONLY, **errors(404)}, summary="Reconnect an MCP",
             description="**Admin.** Drops and re-establishes the MCP session (and refreshes an expiring OAuth token).")
async def reconnect(plugin_id: str, request: Request):
    reg = _reg(request)
    await reg.connect(reg.get(plugin_id))
    return reg.info(reg.get(plugin_id))


@router.post("/plugins/test", dependencies=ADMIN, response_model=PluginTestOut, responses=ADMIN_ONLY,
             summary="Test an MCP connection",
             description="**Admin.** Dry run: connects with the given settings, lists the tools, disconnects. "
                         "Nothing is saved.")
async def test_plugin(body: PluginIn, request: Request):
    """Dry-run connect + list_tools; nothing is persisted."""
    cfg = body.config.model_dump(exclude_none=True)
    validate_config(cfg)
    conn = await request.app.state.manager.test(cfg, body.secrets)
    return {"status": conn.status, "error": conn.error,
            "tools": [{"name": t["name"], "description": t["description"]} for t in conn.tools]}


@router.get("/plugins/{plugin_id}/tools", response_model=list[ToolInfo], response_model_exclude_unset=True,
            summary="List an MCP's tools",
            description="Tools discovered from the connected MCP, merged with admin overrides (`enabled`, `confirm`). "
                        "Empty when the MCP is not connected.")
def tools(plugin_id: str, request: Request):
    reg = _reg(request)
    overrides = reg.get(plugin_id).tool_overrides or {}
    return [{**t, **overrides.get(t["name"], {})} for t in request.app.state.manager.tools(plugin_id)]


@router.put("/plugins/{plugin_id}/tools", dependencies=ADMIN, response_model=OkOut, responses=ADMIN_ONLY,
            summary="Set tool overrides",
            description="**Admin.** Body maps tool name to `{enabled, confirm}`. Disabled tools disappear from chat; "
                        "`confirm` forces an approval step before the tool runs.")
async def set_tool_overrides(plugin_id: str, overrides: dict, request: Request):
    reg = _reg(request)
    known = {t["name"]: t for t in request.app.state.manager.tools(plugin_id)}
    kept = {}
    for name, ov in overrides.items():  # keep only real deviations: defaults must keep following the server's own hints
        default_confirm = not known[name]["read_only"] if name in known else True
        item = {}
        if ov.get("enabled") is False:
            item["enabled"] = False
        if "confirm" in ov and bool(ov["confirm"]) != default_confirm:
            item["confirm"] = bool(ov["confirm"])
        if item:
            kept[name] = item
    await reg.update(plugin_id, {"tool_overrides": kept})
    return {"ok": True}


@router.post("/plugins/{plugin_id}/tools/{tool}/call", response_model=ToolCallOut,
             responses=errors(403, 404, 409, 502), summary="Call a tool",
             description="Runs one MCP tool. Tools that are not known to be read-only (or are flagged by an admin) "
                         "return **409** with `{needs_confirmation: true}` unless the body has `confirm: true`. "
                         "This is the approval gate for write actions.")
async def call_tool(plugin_id: str, tool: str, body: ToolCall, request: Request):
    reg, mgr = _reg(request), request.app.state.manager
    row = reg.get(plugin_id)
    meta = next((t for t in mgr.tools(plugin_id) if t["name"] == tool), None)
    if not meta:
        raise HTTPException(404, "tool not found (is the plugin connected?)")
    ov = (row.tool_overrides or {}).get(tool, {})
    if ov.get("enabled") is False:
        raise HTTPException(403, "tool is disabled")
    needs_confirm = ov.get("confirm", not meta["read_only"])  # unknown tools => confirm
    if needs_confirm and not body.confirm:
        raise HTTPException(409, {"needs_confirmation": True, "tool": tool, "args": body.args})
    try:
        return await mgr.call_tool(plugin_id, tool, body.args)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, str(e)) from e


# ---- OAuth (single user) ---------------------------------------------------
@router.get("/oauth/{plugin_id}/start", dependencies=ADMIN, tags=["oauth"], response_model=UrlOut,
            responses={**ADMIN_ONLY, **errors(404, 422)}, summary="Start OAuth sign-in",
            description="**Admin.** Returns the provider's authorization URL (authorization code with PKCE). After "
                        "consent the provider redirects the browser to `/api/oauth/callback`.")
async def oauth_start(plugin_id: str, request: Request):
    return {"url": await oauth.start(_reg(request).get(plugin_id))}


def _popup_page(status: int, message: str) -> HTMLResponse:
    """A tiny page for the sign-in window when something stops it before the provider (a popup has no app around it)."""
    body = (f"<!doctype html><meta charset=utf-8><title>Sign-in</title><body style=\"font-family:Helvetica,Arial,sans-serif;"
            f"max-width:34rem;margin:3rem auto;padding:0 1rem;color:#1B2733\"><h2>Sign-in could not start</h2>"
            f"<p>{html.escape(str(message))}</p><p>You can close this window.</p></body>")
    return HTMLResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


@public.get("/oauth/{plugin_id}/launch", response_class=RedirectResponse, status_code=302,
            responses={302: {"description": "Redirects the sign-in window to the provider's authorization page."},
                       401: {"description": "No valid session cookie in this browser (a small HTML page explains)."},
                       403: {"description": "Not an administrator, or opened from another site (HTML page)."},
                       404: {"description": "Unknown integration (HTML page)."},
                       422: {"description": "The integration's OAuth settings are incomplete (HTML page says what to fix)."}},
            summary="Open the OAuth sign-in window",
            description="**Public, but needs the app's session cookie.** The UI's *OAuth sign-in* button opens this URL in a new "
                        "window. Every visit starts a brand-new sign-in (fresh one-time `state` and PKCE verifier) and redirects "
                        "to the provider, so retrying after a failure always works. The session cookie is `SameSite=Strict`, "
                        "and requests that browsers mark as coming from another site are refused, so a link on another site "
                        "cannot start a sign-in. Only administrators may use it.")
async def oauth_launch(plugin_id: str, request: Request):
    if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "same-site", "none"):
        return _popup_page(403, "This link can only be opened from the app.")
    user = core_auth.user_from_refresh_cookie(request.cookies.get("hub_rt"))
    if not user:
        return _popup_page(401, "Your session was not found in this window. Close it, sign in to the app again, then retry.")
    if user.role != "admin":
        return _popup_page(403, "Only administrators can sign integrations in.")
    try:
        url = await oauth.start(_reg(request).get(plugin_id))  # fresh state + PKCE on every visit
    except HTTPException as e:
        return _popup_page(e.status_code, e.detail)
    return RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})


@public.get("/oauth/callback", response_class=RedirectResponse, status_code=307,
            responses={307: {"description": "Redirects to the app with `?oauth=ok&plugin=<id>`, or on failure "
                                            "`?oauth=error[&plugin=<id>&reason=<oauth error code>]`."},
                       **errors(400, 502)},
            summary="OAuth redirect target",
            description="**Public (single-use `state`).** The OAuth provider sends the browser here with `code` and "
                        "`state`. Tokens are exchanged, saved to the credential store and the MCP is connected.")
async def oauth_callback(request: Request, code: str = "", state: str = "", error: str = "", error_description: str = ""):
    if error or not code:
        # Only a state this app issued (single use) identifies the plugin or earns a reason; anything else gets a bare
        # error flag, so a crafted link cannot make the UI display attacker-chosen text.
        pend = await cache.pop_json(f"oauth:state:{state}") if state else None
        log.warning("OAuth sign-in rejected by the provider: plugin=%s error=%r description=%r",
                    pend["plugin_id"] if pend else "unknown", (error or "no code")[:60], error_description[:200])
        query = {"oauth": "error"}
        if pend:
            query["plugin"] = pend["plugin_id"]
            if error in OAUTH_ERRORS:
                query["reason"] = error
        return RedirectResponse(f"{rt.frontend_url}/?{urlencode(query)}")
    reg = _reg(request)
    pid = await oauth.finish(state, code)
    await reg.connect(reg.get(pid))
    return RedirectResponse(f"{rt.frontend_url}/?oauth=ok&plugin={pid}")
