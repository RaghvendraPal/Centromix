"""A dropped TLS handshake while opening an MCP session is retried; real errors are not."""
import asyncio

import httpx

from app.core.mcp_manager import Conn, MCPClientManager


def run_with(failures):
    m, calls = MCPClientManager(), []

    async def fake_session(self, conn, cfg):
        calls.append(1)
        if len(calls) <= len(failures):
            raise failures[len(calls) - 1]
        conn.status = "ready"
        conn.ready.set()

    MCPClientManager._session = fake_session
    conn = Conn(name="t")
    asyncio.run(m._run(conn, {"url": "http://x"}, {}))
    return conn, len(calls)


def test_connect_errors_are_retried_until_it_works():
    orig = MCPClientManager._session
    try:
        conn, n = run_with([httpx.ConnectError(""), httpx.ConnectError("")])
        assert n == 3 and conn.status == "disconnected" and conn.error is None  # ready, then the session ended
    finally:
        MCPClientManager._session = orig


def test_other_errors_fail_at_once_and_retries_are_bounded():
    orig = MCPClientManager._session
    try:
        conn, n = run_with([PermissionError("nope")])
        assert n == 1 and conn.status == "error" and "nope" in conn.error
        conn, n = run_with([httpx.ConnectError("x")] * 5)
        assert n == 3 and conn.status == "error"
    finally:
        MCPClientManager._session = orig
