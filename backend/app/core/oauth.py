"""Generic OAuth2 authorization-code (+PKCE) for plugins, single-user.

Plugin config carries the non-secret parts:
    config["auth"] = {"type": "oauth2", "authorize_url", "token_url", "client_id",
                      "scopes": [...], "registration_url": optional}
With "registration_url" (RFC 7591 dynamic client registration, e.g. Atlassian) no Client ID has to be entered: the app
registers itself as a public client once and remembers the client id (re-registers if the redirect URI changes).
Secrets (encrypted at rest): CLIENT_SECRET (optional), ACCESS_TOKEN, REFRESH_TOKEN, EXPIRES_AT.
Plugin headers should reference ${ACCESS_TOKEN}.
"""
import asyncio
import base64
import hashlib
import secrets as pysecrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from . import cache
from .runtime_settings import rt
from .db import SessionLocal
from .models import Plugin
from . import secret_store

OAUTH_STATE_TTL = 600  # state + PKCE verifier live in Redis for 10 minutes


def redirect_uri() -> str:
    return f"{rt.public_api_url.rstrip('/')}/api/oauth/callback"


def is_oauth(config: dict) -> bool:
    return (config.get("auth") or {}).get("type") == "oauth2"


async def _register(plugin: Plugin) -> dict:
    """Dynamic client registration. Returns the updated auth config (also saved on the plugin)."""
    auth = dict(plugin.config["auth"])
    body = {"client_name": "Centromix", "redirect_uris": [redirect_uri()],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"}
    last: Exception | None = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post(auth["registration_url"], json=body)
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:  # nothing was sent: safe to retry
            last = e
            await asyncio.sleep(0.4 * (attempt + 1))
        except httpx.HTTPError as e:
            raise HTTPException(502, f"client registration failed ({type(e).__name__}); try again") from e
    else:
        raise HTTPException(502, f"could not reach the provider's registration endpoint ({type(last).__name__}); "
                                 f"check the network or proxy, then try again")
    if r.status_code >= 400 or not r.json().get("client_id"):
        raise HTTPException(502, f"client registration was refused ({r.status_code}): {r.text[:200]}")
    auth.update(client_id=r.json()["client_id"], registered_redirect=redirect_uri())
    with SessionLocal() as db:
        row = db.get(Plugin, plugin.id)
        row.config = {**row.config, "auth": auth}
        db.commit()
    plugin.config = {**plugin.config, "auth": auth}
    if r.json().get("client_secret"):
        s = secret_store.get(secret_store.PLUGIN_REF.format(plugin.id))
        s["CLIENT_SECRET"] = r.json()["client_secret"]
        secret_store.put(secret_store.PLUGIN_REF.format(plugin.id), s)
        with SessionLocal() as db:
            row = db.get(Plugin, plugin.id)
            row.secret_names = sorted(s)
            db.commit()
    return auth


async def start(plugin: Plugin) -> str:
    auth = plugin.config.get("auth") or {}
    if not auth.get("authorize_url"):
        raise HTTPException(422, f"{plugin.name} has no OAuth authorize URL configured")
    if auth.get("registration_url") and (not auth.get("client_id") or auth.get("registered_redirect") != redirect_uri()):
        auth = await _register(plugin)
    if not auth.get("client_id"):
        raise HTTPException(
            422, f"{plugin.name} has no OAuth Client ID saved yet. Open Integrations > Installed > {plugin.name}, enter the "
                 f"Client ID (and Client secret) under \"OAuth app\", click Save changes, then try OAuth sign-in again. "
                 f"Register this redirect URI with the provider: {redirect_uri()}")
    verifier = pysecrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = pysecrets.token_urlsafe(24)
    await cache.set_json(f"oauth:state:{state}", {"plugin_id": plugin.id, "verifier": verifier}, OAUTH_STATE_TTL)
    q = {
        "response_type": "code",
        "client_id": auth["client_id"],
        "redirect_uri": redirect_uri(),
        "scope": " ".join(auth.get("scopes", [])),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    if auth.get("registration_url"):  # MCP spec / RFC 8707: name the MCP server the token is for
        q["resource"] = plugin.config["url"]
        q["prompt"] = "consent"  # Atlassian's consent step rejects the request (invalid_request) without it
    return f"{auth['authorize_url']}?{urlencode(q)}"


def _store_tokens(plugin_id: str, tok: dict) -> None:
    with SessionLocal() as db:
        row = db.get(Plugin, plugin_id)
        s = secret_store.get(secret_store.PLUGIN_REF.format(plugin_id))
        s["ACCESS_TOKEN"] = tok["access_token"]
        if tok.get("refresh_token"):
            s["REFRESH_TOKEN"] = tok["refresh_token"]
        s["EXPIRES_AT"] = str(int(time.time()) + int(tok.get("expires_in", 3600)))
        secret_store.put(secret_store.PLUGIN_REF.format(plugin_id), s)
        row.secret_names = sorted(s)
        db.commit()


async def _token_request(plugin: Plugin, data: dict) -> dict:
    auth = plugin.config["auth"]
    s = secret_store.get(secret_store.PLUGIN_REF.format(plugin.id))
    data = {**data, "client_id": auth["client_id"]}
    if auth.get("registration_url"):
        data["resource"] = plugin.config["url"]
    if s.get("CLIENT_SECRET"):
        data["client_secret"] = s["CLIENT_SECRET"]
    last: Exception | None = None
    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=20) as c:
                r = await c.post(auth["token_url"], data=data)
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            # The connection never got established, so nothing was sent and the one-time code is still unused:
            # safe to retry (flaky proxies and gateways drop some TLS handshakes).
            last = e
            await asyncio.sleep(0.4 * (attempt + 1))
        except httpx.HTTPError as e:
            # Failed after the request may have reached the provider (the one-time code may be used up): do NOT retry.
            raise HTTPException(502, f"the provider's token endpoint failed ({type(e).__name__}); start the sign-in again") from e
    else:
        raise HTTPException(502, f"could not reach the provider's token endpoint after 3 tries ({type(last).__name__}); "
                                 f"check the network or proxy, then start the sign-in again")
    if r.status_code >= 400:
        raise HTTPException(502, f"token endpoint error {r.status_code}: {r.text[:300]}")
    return r.json()


async def finish(state: str, code: str) -> str:
    pend = await cache.pop_json(f"oauth:state:{state}")
    if not pend:
        raise HTTPException(400, "unknown or expired OAuth state")
    with SessionLocal() as db:
        plugin = db.get(Plugin, pend["plugin_id"])
    tok = await _token_request(
        plugin,
        {"grant_type": "authorization_code", "code": code,
         "redirect_uri": redirect_uri(), "code_verifier": pend["verifier"]},
    )
    _store_tokens(plugin.id, tok)
    return plugin.id


async def ensure_fresh(plugin: Plugin) -> None:
    """Refresh the access token if it expires within 2 minutes."""
    if not is_oauth(plugin.config):
        return
    s = secret_store.get(secret_store.PLUGIN_REF.format(plugin.id))
    if not s.get("REFRESH_TOKEN") or int(s.get("EXPIRES_AT", 0)) - time.time() > 120:
        return
    tok = await _token_request(plugin, {"grant_type": "refresh_token", "refresh_token": s["REFRESH_TOKEN"]})
    _store_tokens(plugin.id, tok)


def has_token(plugin: Plugin) -> bool:
    return "ACCESS_TOKEN" in (plugin.secret_names or [])
