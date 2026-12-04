"""Plugin registry: DB-backed plugin config + glue to the MCP manager."""
import asyncio
import json
import logging
import ipaddress
import os
import re
import time
from pathlib import Path
from datetime import datetime
from urllib.parse import parse_qs, urlparse

import yaml
from fastapi import HTTPException

from .config import settings
from .runtime_settings import rt
from .db import SessionLocal
from .models import Plugin
from app.integrations import discover

from . import bundled, cache, oauth
from .mcp_manager import MCPClientManager
from . import secret_store

log = logging.getLogger(__name__)
CATALOG_PATH = Path(os.environ.get("PLUGIN_CATALOG", Path(__file__).resolve().parents[3] / "plugins" / "catalog.yaml"))
GENERIC_MENU = [{"label": "Tools", "page": "generic_tools", "icon": "🧰"}]


def load_catalog() -> list[dict]:
    return yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))["catalog"] if CATALOG_PATH.exists() else []


def _require_https(url: str, label: str) -> None:
    """OAuth URLs carry secrets (the token endpoint receives the client secret): https only, except for a local
    development provider on the loopback address. Link-local addresses (cloud metadata) are never allowed."""
    u = urlparse(url or "")
    host = u.hostname or ""
    try:
        if ipaddress.ip_address(host).is_link_local:
            raise HTTPException(422, f"OAuth {label} must not point at a link-local address")
    except ValueError:
        pass
    if u.scheme == "https" and host:
        return
    if u.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return
    raise HTTPException(422, f"OAuth {label} must start with https:// (the client secret is sent to it)")


_PLACEHOLDER = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


def referenced_secrets(config: dict) -> set[str]:
    """Names of the ${PLACEHOLDERS} a plugin's settings refer to."""
    text = json.dumps(config)
    basic = {n for m in re.finditer(r"\$\{basic:([A-Za-z0-9_]+):([A-Za-z0-9_]+)\}", text) for n in m.groups()}
    return set(_PLACEHOLDER.findall(text)) | basic


_SENSITIVE_NAME = re.compile(r"(authorization|token|secret|passw|api[-_]?key|credential|cookie|bearer)", re.I)
_SENSITIVE_ARG = re.compile(r"(token|secret|passw\w*|api[-_]?key)\s*[=:]\s*(?!\$\{)\S+", re.I)


def _literal_secret(where: str) -> HTTPException:
    return HTTPException(
        422, f"The {where} looks like a credential typed directly into the settings, which would be stored unencrypted in "
             f"the database. Put the value in the Secrets box (for example named TOKEN) and reference it here as "
             f"${{TOKEN}}: it is then saved in the credential store ({secret_store.active_id()}) instead.")


def _check_no_literal_secrets(config: dict) -> None:
    """Only values in the Secrets box go to the credential store. Everything in `config` is plain text in Postgres,
    so credential-looking values there must be `${PLACEHOLDERS}`."""
    for section in ("headers", "env"):
        for key, val in (config.get(section) or {}).items():
            if isinstance(val, str) and val.strip() and "${" not in val and _SENSITIVE_NAME.search(str(key)):
                raise _literal_secret(f'{section[:-1] if section == "headers" else section} value "{key}"')
    for arg in config.get("args") or []:
        if isinstance(arg, str) and _SENSITIVE_ARG.search(arg):
            raise _literal_secret("command arguments")
    u = urlparse(config.get("url") or "")
    if u.username or u.password:
        raise _literal_secret("URL (it contains a user name or password)")
    for name, values in parse_qs(u.query).items():
        if _SENSITIVE_NAME.search(name) and any(v and "${" not in v for v in values):
            raise _literal_secret(f'URL parameter "{name}"')


def _same_url(a: str, b: str) -> bool:
    norm = lambda u: (u or "").split("?")[0].rstrip("/").lower()  # noqa: E731
    return bool(norm(a)) and norm(a) == norm(b)


def validate_config(config: dict, *, trusted: bool = False) -> None:
    _check_no_literal_secrets(config)
    for key, label in (("authorize_url", "authorize URL"), ("token_url", "token URL")):
        if _same_url(config.get("url", ""), (config.get("auth") or {}).get(key, "")):
            raise HTTPException(422, f"The MCP server URL is the same as the OAuth {label}. The MCP server URL is where "
                                     f"the MCP server runs; the OAuth URLs belong to the provider's sign-in and are "
                                     f"already filled in.")
    for key in ("authorize_url", "token_url", "registration_url"):
        if (config.get("auth") or {}).get(key):
            _require_https(config["auth"][key], key.replace("_", " "))
    for scope in (config.get("auth") or {}).get("scopes", []):
        if not re.fullmatch(r"[A-Za-z0-9:_.\-/]+", scope):
            raise HTTPException(422, f"'{scope}' is not a valid OAuth scope. Scopes are separated by spaces and contain only "
                                     f"letters, digits and : _ . - / (no brackets, quotes or commas).")
    t = config.get("transport", "streamable_http")
    if t not in ("streamable_http", "sse", "stdio"):
        raise HTTPException(422, f"unknown transport '{t}'")
    if t == "stdio":
        if not rt.allow_stdio_from_ui and not trusted and not bundled.is_bundled(config):
            raise HTTPException(403, "stdio MCPs from the UI are disabled (ALLOW_STDIO_FROM_UI=false)")
        if not config.get("command"):
            raise HTTPException(422, "command is required for stdio")
        return
    url = config.get("url", "")
    if url:
        host = urlparse(url).hostname or ""
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_link_local:  # e.g. cloud metadata 169.254.169.254
                raise HTTPException(422, "link-local addresses are not allowed")
        except ValueError:
            pass


def slugify(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "plugin"


def is_configured(config: dict) -> bool:
    return bool(config.get("command") if config.get("transport") == "stdio" else config.get("url"))


class PluginRegistry:
    def __init__(self, manager: MCPClientManager) -> None:
        self.manager = manager
        manager.revive = self.revive  # lets the manager reconnect a dead session on demand
        self.secret_errors: dict[str, str] = {}  # plugin id -> why its credentials could not be loaded

    # ---- seed / startup --------------------------------------------------
    def remove_desktop_demo_configuration(self) -> None:
        if not settings.desktop_mode:
            return
        with SessionLocal() as db:
            webex = db.get(Plugin, "webex")
            if webex and (webex.config or {}).get("mock") == "webex":
                webex.config = {key: value for key, value in webex.config.items() if key != "mock"}
            jira = db.get(Plugin, "jira-demo")
            if jira and (jira.config or {}).get("mock") == "jira":
                jira.config = {key: value for key, value in jira.config.items() if key != "mock"}
                jira.enabled = False
            db.commit()

    def seed(self) -> None:
        with SessionLocal() as db:
            if db.get(Plugin, "webex"):
                return
            db.add(
                Plugin(
                    id="webex",
                    name="Webex",
                    icon="💬",
                    enabled=True,  # R9: Webex enabled by default
                    source="seed",
                    adapter="webex",
                    config={
                        "transport": "streamable_http",
                        "url": settings.webex_mcp_url,
                        "headers": {"Authorization": "Bearer ${ACCESS_TOKEN}"},
                        "auth": {
                            "type": "oauth2",
                            "authorize_url": "https://webexapis.com/v1/authorize",
                            "token_url": "https://webexapis.com/v1/access_token",
                            "client_id": settings.webex_client_id,
                            # spark:mcp is required to connect to the Webex MCP server; the others cover this app's
                            # features: read spaces/messages, send messages. Add more scopes in the UI if you need them.
                            "scopes": ["spark:mcp", "spark:messages_read", "spark:messages_write", "spark:rooms_read"],
                        },
                    },
                    secret_names=["CLIENT_SECRET"] if settings.webex_client_secret else [],
                )
            )
            db.commit()
        if settings.webex_client_secret:
            secret_store.put(secret_store.PLUGIN_REF.format("webex"), {"CLIENT_SECRET": settings.webex_client_secret})

    async def start_all(self) -> None:
        with SessionLocal() as db:
            rows = db.query(Plugin).filter(Plugin.enabled.is_(True)).all()
        await asyncio.gather(*(self.connect(r) for r in rows if is_configured(r.config)))

    async def revive(self, plugin_id: str) -> bool:
        """Reconnect a plugin whose MCP session died: fresh credentials (token refresh included), new session."""
        with SessionLocal() as db:
            row = db.get(Plugin, plugin_id)
        if not row or not row.enabled:
            return False
        for attempt in (1, 2):  # one quick retry: some networks drop a connection attempt at random
            conn = await self.connect(row)
            if conn and conn.status == "ready":
                return True
            if attempt == 1:
                await asyncio.sleep(1)
        return False

    async def supervise(self, interval: float | None = None, max_delay: float = 300.0) -> None:
        """Keep every enabled MCP connected. If a session died (network drop, server restart) and nobody is calling it,
        reconnect in the background with growing delays, so the status heals by itself instead of staying red until
        someone clicks. Plugins that still wait for a sign-in or have no settings are left alone."""
        base = interval if interval is not None else settings.mcp_supervisor_interval
        delay: dict[str, float] = {}  # plugin id -> current backoff
        due: dict[str, float] = {}  # plugin id -> monotonic time of the next attempt
        while True:
            await asyncio.sleep(base)
            now = time.monotonic()
            for row in self.list_all():
                if not row.enabled or not is_configured(row.config):
                    continue
                status = self.manager.info(row.id)["status"]
                if status in ("ready", "connecting"):
                    delay.pop(row.id, None)
                    due.pop(row.id, None)
                    continue
                if oauth.is_oauth(row.config) and not oauth.has_token(row):
                    continue  # waiting for the user to sign in
                if now < due.get(row.id, 0):
                    continue
                try:
                    ok = await self.revive(row.id)
                except Exception as e:  # noqa: BLE001  never let the supervisor die
                    log.warning("supervisor: reconnecting '%s' failed: %s", row.id, e)
                    ok = False
                if ok:
                    log.info("supervisor: '%s' is connected again", row.id)
                    delay.pop(row.id, None)
                    due.pop(row.id, None)
                else:
                    delay[row.id] = min(delay.get(row.id, base) * 2, max_delay)
                    due[row.id] = time.monotonic() + delay[row.id]

    async def connect(self, row: Plugin):
        await cache.invalidate_prefix(f"p:{row.id}:")  # new session/token => drop cached responses
        if oauth.is_oauth(row.config):
            if not oauth.has_token(row):
                return None  # waits for the user to click "Connect" in the UI
            await oauth.ensure_fresh(row)
            row = self.get(row.id)
        try:
            secrets = secret_store.get(secret_store.PLUGIN_REF.format(row.id))
        except Exception as e:  # noqa: BLE001  credential store unreachable / misconfigured
            self.secret_errors[row.id] = f"credential store: {e}"[:300]
            return None
        missing = sorted(n for n in referenced_secrets(row.config) if not secrets.get(n))
        if missing:  # say so by name instead of failing later with an obscure error such as `Illegal header value b'Bearer '`
            self.secret_errors[row.id] = (f"missing secret(s): {', '.join(missing)}. Open Integrations > {row.name} and "
                                          f"enter them in the Secrets box.")[:300]
            await self.manager.disconnect(row.id)
            return None
        self.secret_errors.pop(row.id, None)
        return await self.manager.connect(row.id, row.config, secrets)

    # ---- queries ---------------------------------------------------------
    def get(self, plugin_id: str) -> Plugin:
        with SessionLocal() as db:
            row = db.get(Plugin, plugin_id)
        if not row:
            raise HTTPException(404, "plugin not found")
        return row

    def list_all(self) -> list[Plugin]:
        with SessionLocal() as db:
            return db.query(Plugin).order_by(Plugin.name).all()

    def info(self, row: Plugin) -> dict:
        live = self.manager.info(row.id)
        status = live["status"]
        if not row.enabled:
            status = "disabled"
        elif not is_configured(row.config):
            status = "needs_config"
        elif row.id in self.secret_errors:
            status = "error"
        elif oauth.is_oauth(row.config) and not oauth.has_token(row):
            status = "needs_auth"
        return {
            "id": row.id,
            "name": row.name,
            "icon": row.icon,
            "enabled": row.enabled,
            "source": row.source,
            "adapter": row.adapter,
            "config": row.config,
            "secret_names": sorted(row.secret_names or []),  # names only, never values
            "status": status,
            "error": (self.secret_errors.get(row.id) or live["error"]) if row.enabled else None,
            "tool_count": live["tool_count"] if row.enabled else 0,
            "menu": self._menu(row),
        }

    def _menu(self, row: Plugin) -> list[dict]:
        adapter = row.adapter
        if not adapter:  # an integration that has these tools gets that integration's pages, whatever it was named when it was added
            names = {t["name"] for t in self.manager.tools(row.id)}
            adapter = next((a for tool, a in (("jira_search", "jira"), ("webex-list-meetings", "webex_meetings"), ("github_my_pull_requests", "github")) if tool in names), None)
        integ = discover().get(adapter or "")
        if not integ:
            return GENERIC_MENU
        return [{"label": m.label, "page": m.page, "icon": m.icon} for m in integ.menu]

    # ---- mutations -------------------------------------------------------
    async def create(self, data: dict) -> Plugin:
        data["config"] = {k: v for k, v in data["config"].items() if v is not None}
        validate_config(data["config"])
        pid = data.get("id") or slugify(data["name"])
        with SessionLocal() as db:
            if db.get(Plugin, pid):
                raise HTTPException(409, f"plugin '{pid}' already exists")
            row = Plugin(
                id=pid,
                name=data["name"],
                icon=data.get("icon") or "🔌",
                enabled=data.get("enabled", True),
                source=data.get("source", "custom"),
                adapter=data.get("adapter"),
                config=data["config"],
                secret_names=sorted(k for k, v in (data.get("secrets") or {}).items() if v),
            )
            db.add(row)
            db.commit()
        secrets = {k: v for k, v in (data.get("secrets") or {}).items() if v}
        if secrets:
            try:
                secret_store.put(secret_store.PLUGIN_REF.format(pid), secrets)
            except Exception as e:  # noqa: BLE001  store down / denied: do not keep a plugin without its credentials
                with SessionLocal() as db:
                    stale = db.get(Plugin, pid)
                    if stale:
                        db.delete(stale)
                        db.commit()
                raise HTTPException(502, f"could not save the credentials to the credential store "
                                         f"({secret_store.active_id()}): {e}"[:400]) from e
        if row.enabled and is_configured(row.config):
            await self.connect(row)
        return row

    async def update(self, plugin_id: str, data: dict) -> Plugin:
        with SessionLocal() as db:
            row = db.get(Plugin, plugin_id)
            if not row:
                raise HTTPException(404, "plugin not found")
            if data.get("config") is not None:
                data["config"] = {k: v for k, v in data["config"].items() if v is not None}
                validate_config(data["config"], trusted=row.source == "seed")
                row.config = data["config"]
            for f in ("name", "icon", "adapter"):
                if data.get(f) is not None:
                    setattr(row, f, data[f])
            if data.get("secrets"):  # merge: only non-empty values overwrite
                try:
                    merged = secret_store.get(secret_store.PLUGIN_REF.format(plugin_id))
                    merged.update({k: v for k, v in data["secrets"].items() if v})
                    secret_store.put(secret_store.PLUGIN_REF.format(plugin_id), merged)
                except Exception as e:  # noqa: BLE001  nothing is committed: the plugin stays exactly as it was
                    raise HTTPException(502, f"could not save the credentials to the credential store "
                                             f"({secret_store.active_id()}): {e}"[:400]) from e
                row.secret_names = sorted(merged)
            if data.get("tool_overrides") is not None:
                row.tool_overrides = data["tool_overrides"]
            row.updated_at = datetime.utcnow()
            db.commit()
        if row.enabled and is_configured(row.config):
            await self.connect(row)
        return row

    async def set_enabled(self, plugin_id: str, enabled: bool) -> Plugin:
        with SessionLocal() as db:
            row = db.get(Plugin, plugin_id)
            if not row:
                raise HTTPException(404, "plugin not found")
            row.enabled = enabled
            db.commit()
        if enabled and is_configured(row.config):
            await self.connect(row)
        elif not enabled:
            await self.manager.disconnect(plugin_id)
            await cache.invalidate_prefix(f"p:{plugin_id}:")
        return row

    async def delete(self, plugin_id: str) -> None:
        await self.manager.disconnect(plugin_id)
        await cache.invalidate_prefix(f"p:{plugin_id}:")
        try:
            secret_store.delete(secret_store.PLUGIN_REF.format(plugin_id))  # don't leave orphaned credentials behind
        except Exception as e:  # noqa: BLE001  (store unreachable: still remove the plugin, but say so)
            log.warning("could not delete credentials of %s from the credential store: %s", plugin_id, e)
        self.secret_errors.pop(plugin_id, None)
        with SessionLocal() as db:
            row = db.get(Plugin, plugin_id)
            if row:
                db.delete(row)
                db.commit()
