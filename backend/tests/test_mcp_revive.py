"""MCPClientManager reconnect rules, with fake sessions (no network)."""
import asyncio

import anyio
import pytest

from app.core.mcp_manager import Conn, MCPClientManager


class Result:
    def __init__(self, text="{}"):
        self.content, self.isError = [type("P", (), {"text": text})()], False


class Dead:
    """A session whose connection is gone."""
    def __init__(self, error):
        self.error, self.calls = error, 0

    async def call_tool(self, tool, args):
        self.calls += 1
        raise self.error


class Alive:
    def __init__(self):
        self.calls = 0

    async def call_tool(self, tool, args):
        self.calls += 1
        return Result('{"ok": true}')


def manager_with(session, status="ready"):
    m = MCPClientManager()
    m._conns["p"] = Conn(status=status, session=session, name="p")
    revives = {"n": 0}

    async def revive(pid):
        revives["n"] += 1
        m._conns[pid] = Conn(status="ready", session=Alive(), name=pid)  # what registry.connect would produce
        return True

    m.revive = revive
    return m, revives


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [anyio.ClosedResourceError(), anyio.BrokenResourceError(), __import__("httpx").ConnectError("x")])
async def test_connection_loss_during_a_call_reconnects_and_retries_once(error):
    m, revives = manager_with(Dead(error))
    res = await m.call_tool("p", "t")
    assert res["json"] == {"ok": True} and revives["n"] == 1


@pytest.mark.asyncio
async def test_a_session_that_is_not_ready_is_reconnected_before_the_call():
    m, revives = manager_with(None, status="error")
    assert (await m.call_tool("p", "t"))["json"] == {"ok": True} and revives["n"] == 1


@pytest.mark.asyncio
async def test_ordinary_tool_errors_and_timeouts_do_not_reconnect():
    for err in (ValueError("bad arguments"), asyncio.TimeoutError()):
        m, revives = manager_with(Dead(err))
        with pytest.raises(type(err)):
            await m.call_tool("p", "t")
        assert revives["n"] == 0


@pytest.mark.asyncio
async def test_gives_up_after_one_reconnect_and_one_retry():
    m = MCPClientManager()
    dead = Dead(anyio.ClosedResourceError())
    m._conns["p"] = Conn(status="ready", session=dead, name="p")
    n = {"n": 0}

    async def revive(pid):
        n["n"] += 1
        m._conns[pid] = Conn(status="ready", session=Dead(anyio.ClosedResourceError()), name=pid)  # still broken
        return True

    m.revive = revive
    with pytest.raises(anyio.ClosedResourceError):
        await m.call_tool("p", "t")
    assert n["n"] == 1  # no reconnect loop


@pytest.mark.asyncio
async def test_failed_reconnect_reports_not_connected_and_without_a_hook_nothing_is_attempted():
    m = MCPClientManager()
    m._conns["p"] = Conn(status="error", session=None, name="p")
    with pytest.raises(RuntimeError, match="not connected"):
        await m.call_tool("p", "t")  # no revive hook
    async def fail(pid): return False
    m.revive = fail
    with pytest.raises(RuntimeError, match="not connected"):
        await m.call_tool("p", "t")


@pytest.mark.asyncio
async def test_concurrent_callers_cause_a_single_reconnect():
    m, revives = manager_with(None, status="error")
    results = await asyncio.gather(*(m.call_tool("p", "t") for _ in range(5)))
    assert all(r["json"] == {"ok": True} for r in results) and revives["n"] == 1


# ---- the background supervisor (backoff and healing), without any network -------------------------------
class FakeRegistry:
    """The real supervise() loop driven by stub rows, a stub manager and a counting revive."""

    def __init__(self, status="error", succeed_on=None):
        from types import SimpleNamespace

        from app.core.registry import PluginRegistry
        self.row = SimpleNamespace(id="x", enabled=True, config={"transport": "streamable_http", "url": "http://a"})
        self.attempts, self.status, self.succeed_on = 0, status, succeed_on
        self.reg = PluginRegistry(MCPClientManager())
        self.reg.list_all = lambda: [self.row]
        self.reg.manager.info = lambda pid: {"status": self.status, "error": None, "tool_count": 0}

        async def revive(pid):
            self.attempts += 1
            if self.succeed_on and self.attempts >= self.succeed_on:
                self.status = "ready"
                return True
            return False

        self.reg.revive = revive

    async def run(self, seconds, **kw):
        task = asyncio.create_task(self.reg.supervise(**kw))
        await asyncio.sleep(seconds)
        task.cancel()
        return self.attempts


@pytest.mark.asyncio
async def test_supervisor_retries_with_growing_delays_not_in_a_tight_loop():
    f = FakeRegistry()
    n = await f.run(1.0, interval=0.02, max_delay=0.3)  # delays 0.04, 0.08, 0.16, 0.3, 0.3 ...
    assert 3 <= n <= 9, n  # retried, but backed off (a tight loop would have made ~50 attempts)


@pytest.mark.asyncio
async def test_supervisor_stops_once_the_connection_is_back():
    f = FakeRegistry(succeed_on=3)
    n = await f.run(0.8, interval=0.02, max_delay=0.1)
    assert n == 3 and f.status == "ready"  # healed on the 3rd attempt, then left alone


@pytest.mark.asyncio
async def test_supervisor_leaves_healthy_disabled_unconfigured_and_unsigned_plugins_alone(monkeypatch):
    for tweak in ({"status": "ready"}, {"status": "connecting"}):
        assert await FakeRegistry(**tweak).run(0.2, interval=0.02) == 0
    f = FakeRegistry(); f.row.enabled = False
    assert await f.run(0.2, interval=0.02) == 0
    f = FakeRegistry(); f.row.config = {"transport": "streamable_http", "url": ""}
    assert await f.run(0.2, interval=0.02) == 0
    f = FakeRegistry()  # OAuth plugin that nobody has signed in yet: it must wait for the user, not hammer the provider
    f.row.config = {"transport": "streamable_http", "url": "http://a", "auth": {"type": "oauth2"}}
    from app.core import oauth
    monkeypatch.setattr(oauth, "has_token", lambda row: False)  # restored automatically after the test
    assert await f.run(0.2, interval=0.02) == 0


@pytest.mark.asyncio
async def test_a_crash_inside_a_reconnect_does_not_kill_the_supervisor():
    f = FakeRegistry()
    calls = {"n": 0}

    async def boom(pid):
        calls["n"] += 1
        raise RuntimeError("boom")

    f.reg.revive = boom
    await f.run(0.6, interval=0.02, max_delay=0.1)
    assert calls["n"] >= 2  # it kept trying after the exception
