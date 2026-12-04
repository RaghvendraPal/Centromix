"""Runtime manager for MCP client sessions (one supervised task per plugin).

Each session lives entirely inside its own asyncio task, because the MCP SDK's
transports use anyio cancel scopes that must be entered/exited in the same task.
"""
import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any

import anyio
import httpx
from mcp import ClientSession, StdioServerParameters
from . import bundled, tool_policy
from mcp.shared.exceptions import McpError
from mcp.types import CONNECTION_CLOSED
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from .runtime_settings import rt
from .secrets import substitute

log = logging.getLogger(__name__)


@dataclass
class Conn:
    status: str = "connecting"  # connecting | ready | error | disconnected
    error: str | None = None
    tools: list[dict] = field(default_factory=list)
    session: ClientSession | None = None
    task: asyncio.Task | None = None
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    name: str = ""


class MCPClientManager:
    def __init__(self) -> None:
        self._conns: dict[str, Conn] = {}
        # Set by the registry: reconnects a plugin with fresh credentials. Used when a session has died.
        self.revive: Callable[[str], Awaitable[bool]] | None = None
        self._revive_locks: dict[str, asyncio.Lock] = {}

    # ---- lifecycle -------------------------------------------------------
    async def connect(self, plugin_id: str, config: dict, secrets: dict[str, str]) -> Conn:
        await self.disconnect(plugin_id)
        conn = Conn(name=plugin_id)
        self._conns[plugin_id] = conn
        conn.task = asyncio.create_task(self._run(conn, config, secrets), name=f"mcp:{plugin_id}")
        try:
            await asyncio.wait_for(conn.ready.wait(), rt.mcp_connect_timeout)
        except asyncio.TimeoutError:
            conn.status, conn.error = "error", "connection timed out"
            conn.stop.set()
        return conn

    async def disconnect(self, plugin_id: str) -> None:
        conn = self._conns.pop(plugin_id, None)
        if conn and conn.task:
            conn.stop.set()
            try:
                await asyncio.wait_for(conn.task, 5)
            except Exception:  # noqa: BLE001
                conn.task.cancel()

    async def shutdown(self) -> None:
        for pid in list(self._conns):
            await self.disconnect(pid)

    async def test(self, config: dict, secrets: dict[str, str]) -> Conn:
        """Dry-run: connect, discover tools, disconnect. Nothing is persisted."""
        conn = Conn()
        task = asyncio.create_task(self._run(conn, config, secrets))
        try:
            await asyncio.wait_for(conn.ready.wait(), rt.mcp_connect_timeout)
        except asyncio.TimeoutError:
            conn.status, conn.error = "error", "connection timed out"
        tools, status, error = conn.tools, conn.status, conn.error
        conn.stop.set()
        try:
            await asyncio.wait_for(task, 5)
        except Exception:  # noqa: BLE001
            task.cancel()
        conn.tools, conn.status, conn.error = tools, status, error
        return conn

    # ---- queries ---------------------------------------------------------
    def info(self, plugin_id: str) -> dict:
        c = self._conns.get(plugin_id)
        if not c:
            return {"status": "disconnected", "error": None, "tool_count": 0}
        return {"status": c.status, "error": c.error, "tool_count": len(c.tools)}

    def tools(self, plugin_id: str) -> list[dict]:
        c = self._conns.get(plugin_id)
        return c.tools if c else []

    def is_ready(self, plugin_id: str) -> bool:
        c = self._conns.get(plugin_id)
        return bool(c and c.status == "ready" and c.session)

    async def _revive(self, plugin_id: str, stale: Conn | None) -> bool:
        """Reconnect a plugin whose session died (server idle timeout, dropped network). One reconnect at a time per
        plugin; callers that waited just use the session the first one made."""
        if self.revive is None:
            return False
        async with self._revive_locks.setdefault(plugin_id, asyncio.Lock()):
            cur = self._conns.get(plugin_id)
            if cur is not None and cur is not stale and cur.session and cur.status == "ready":
                return True  # someone else already reconnected
            log.warning("MCP session '%s' is not usable; reconnecting", plugin_id)
            try:
                return await self.revive(plugin_id)
            except Exception as e:  # noqa: BLE001
                log.warning("reconnecting '%s' failed: %s", plugin_id, e)
                return False

    @staticmethod
    def _is_dead_session(e: BaseException) -> bool:
        """Errors that mean the connection itself is gone (not a tool error, not a slow tool)."""
        if isinstance(e, (anyio.ClosedResourceError, anyio.BrokenResourceError, httpx.TransportError)):
            return True
        return isinstance(e, McpError) and getattr(getattr(e, "error", None), "code", None) == CONNECTION_CLOSED

    async def call_tool(self, plugin_id: str, tool: str, args: dict | None = None) -> dict[str, Any]:
        for attempt in (1, 2):
            c = self._conns.get(plugin_id)
            if not (c and c.session and c.status == "ready"):
                if attempt == 1 and await self._revive(plugin_id, c):
                    continue
                raise RuntimeError(f"plugin '{plugin_id}' is not connected")
            try:
                res = await asyncio.wait_for(c.session.call_tool(tool, args or {}), rt.mcp_call_timeout)
                break
            except Exception as e:  # noqa: BLE001
                if attempt == 1 and self._is_dead_session(e) and await self._revive(plugin_id, c):
                    continue  # the session had died: reconnected, try the call once more
                raise
        text = "\n".join(getattr(p, "text", "") for p in res.content if getattr(p, "text", None))
        data = None
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            pass
        return {"is_error": bool(res.isError), "text": text, "json": data}

    # ---- internals -------------------------------------------------------
    async def _run(self, conn: Conn, config: dict, secrets: dict[str, str]) -> None:
        try:
            for attempt in range(3):
                try:
                    await self._session(conn, substitute(config, secrets))
                    break
                except asyncio.CancelledError:
                    raise
                except BaseException as e:  # noqa: BLE001
                    # Connections that never got established (a dropped TLS handshake on a flaky proxy) are retried;
                    # nothing reached the server yet, so this is safe. Anything else fails at once.
                    if conn.ready.is_set() or attempt == 2 or not _is_connect_failure(e):
                        raise
                    await asyncio.sleep(0.5 * (attempt + 1))
        except asyncio.CancelledError:
            raise
        except BaseException as e:  # noqa: BLE001  (ExceptionGroup from anyio too)
            conn.status, conn.error = "error", _flatten(e)
            log.warning("MCP session '%s' failed: %s", conn.name or "?", conn.error)
        finally:
            conn.session = None
            if conn.status == "ready":
                conn.status = "disconnected"
            conn.ready.set()

    async def _session(self, conn: Conn, cfg: dict) -> None:
        async with AsyncExitStack() as stack:
            streams = await self._open_transport(stack, cfg)
            session = await stack.enter_async_context(ClientSession(streams[0], streams[1]))
            await session.initialize()
            listed = await session.list_tools()
            conn.tools = [
                {
                    "name": t.name,
                    "description": t.description or "",
                    "input_schema": t.inputSchema,
                    "read_only": tool_policy.is_read_only(t.name, getattr(t.annotations, "readOnlyHint", None) if t.annotations else None,
                                                          getattr(t.annotations, "destructiveHint", None) if t.annotations else None),
                    "destructive": tool_policy.is_destructive(t.name, getattr(t.annotations, "destructiveHint", None) if t.annotations else None),
                }
                for t in listed.tools
            ]
            conn.session, conn.status = session, "ready"
            conn.ready.set()
            await conn.stop.wait()

    async def _open_transport(self, stack: AsyncExitStack, cfg: dict):
        t = cfg.get("transport", "streamable_http")
        if t == "stdio":
            if not rt.allow_stdio_from_ui and not cfg.get("_trusted") and not bundled.is_bundled(cfg):
                raise PermissionError("stdio transport is disabled (set ALLOW_STDIO_FROM_UI=true)")
            params = StdioServerParameters(
                command=cfg["command"], args=cfg.get("args", []), env=cfg.get("env") or None
            )
            return await stack.enter_async_context(stdio_client(params))
        if not cfg.get("url"):
            raise ValueError("url is required")
        headers = cfg.get("headers") or None
        if t == "sse":
            return await stack.enter_async_context(sse_client(cfg["url"], headers=headers))
        return await stack.enter_async_context(streamablehttp_client(cfg["url"], headers=headers))


def _is_connect_failure(e: BaseException) -> bool:
    if isinstance(e, BaseExceptionGroup):
        return all(_is_connect_failure(x) for x in e.exceptions)
    return isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout))


def _flatten(e: BaseException) -> str:
    if isinstance(e, BaseExceptionGroup):
        return "; ".join(_flatten(x) for x in e.exceptions)
    return f"{type(e).__name__}: {e}"
