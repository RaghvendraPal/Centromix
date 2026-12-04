"""The hub's Webex tools for the agent: time windows, unread by read marker, attention, identity. Time is frozen at
2026-10-10 12:00 UTC (the fake server's data is dated that day), and the tools run inside the app's event loop."""
import asyncio
import os
import re
from datetime import datetime, timezone

import pytest

from app.core import agent, cache, skills
from app.core.db import SessionLocal
from app.integrations.webex import agent_tools as at
from app.integrations.webex.models import ReadMarker

PW = "correct-horse-battery"
FAKE = os.path.join(os.path.dirname(__file__), "fakes", "fake_webex_mcp.py")
NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


@pytest.fixture(scope="module")
def webex(client, admin):
    orig = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "webex")["config"]
    client.put("/api/settings", headers=admin, json={"values": {"allow_stdio_from_ui": True}})
    r = client.put("/api/plugins/webex", headers=admin, json={"config": {"transport": "stdio", "command": "python", "args": [FAKE]}})
    assert r.status_code == 200 and r.json()["status"] == "ready", r.text
    yield
    client.put("/api/plugins/webex", headers=admin, json={"config": orig})
    client.delete("/api/settings/allow_stdio_from_ui", headers=admin)


@pytest.fixture
def tools(client, webex, monkeypatch):
    """name -> callable(args) that runs the hub tool inside the app's loop, with time frozen."""
    monkeypatch.setattr(at, "now", lambda: NOW)
    state = client.app.state

    async def prep():
        for k in ("spaces2", "identity"):
            await cache.delete(f"p:webex:{k}")
        with SessionLocal() as db:
            db.query(ReadMarker).delete()
            db.commit()

    client.portal.call(prep)
    row = state.registry.get("webex")
    built = {t.name: t for t in at.provider(row, state.manager)}

    def call(tool_name, **args):
        return client.portal.call(built[tool_name].handler, args)

    return call


def test_find_space_matches_words_and_lists_the_most_recent_first(tools):
    r = tools("hub_webex_find_space", name="alpha")
    assert [m["id"] for m in r["matches"]] == ["R1"]
    r = tools("hub_webex_find_space", name="a")  # four titles contain an a: most recently active first
    assert r["total_matches"] == 4 and r["matches"][0]["id"] == "R5"
    assert tools("hub_webex_find_space", name="nothing like this")["matches"] == []


def test_read_space_returns_only_the_requested_period_oldest_first(tools):
    r = tools("hub_webex_read_space", space="Busy room", since_hours=6)  # 06:00 to 12:00: messages 6 and 7
    assert r["messages_in_window"] == 2 and r["cut_short"] is False
    assert [re.search(r"msg \d", x).group(0) for x in r["transcript"]] == ["msg 6", "msg 7"]
    assert tools("hub_webex_read_space", space="R3", since_days=1)["messages_in_window"] == 7
    assert tools("hub_webex_read_space", space="Busy room", since_hours=1)["messages_in_window"] == 0


def test_read_space_marks_thread_replies_and_asks_when_the_name_is_ambiguous_or_unknown(tools):
    r = tools("hub_webex_read_space", space="Release threads", since_days=1)
    assert [x.count("↳") for x in r["transcript"]] == [0, 1, 0, 1]
    amb = tools("hub_webex_read_space", space="a", since_days=1)
    assert "ask the user" in amb["error"] and len(amb["candidates"]) >= 2
    assert "no space matches" in tools("hub_webex_read_space", space="zzz", since_days=1)["error"]


def test_a_bad_start_time_is_explained():
    with pytest.raises(ValueError, match="since_iso"):
        at.cutoff({"since_iso": "yesterday-ish"}, 24)


def test_reading_pages_back_until_the_start_of_the_window():
    class A:  # 250 messages, one per minute; the newest `limit` older than `before`
        calls = 0

        async def get_messages(self, sid, limit, before, fresh):
            A.calls += 1
            ms = [{"id": f"m{i}", "created": f"2026-10-10T{i // 60:02d}:{i % 60:02d}:00.000Z"} for i in range(250)]
            ms = [m for m in ms if not before or m["created"] < before][-limit:]
            return ms

    msgs, capped = asyncio.run(at.read_since(A(), "s", "2026-10-10T01:00:00.000Z", 500))  # minutes 60..249 = 190 messages
    assert len(msgs) == 190 and msgs[0]["id"] == "m60" and capped is False and A.calls == 2
    msgs, capped = asyncio.run(at.read_since(A(), "s", "2026-10-10T00:00:00.000Z", 120))  # window has 250, cap 120
    assert len(msgs) == 120 and msgs[-1]["id"] == "m249" and capped is True


def test_unread_counts_per_space_and_sender_and_skips_my_own_messages(tools):
    r = tools("hub_webex_unread")
    by_space = {s["title"]: s for s in r["unread_spaces"]}
    assert by_space["Team Alpha"]["unread"] == 2 and by_space["Anna Smith"]["unread"] == 1
    assert by_space["Ben Ortiz"]["unread"] == 1  # Ben's ping counts, my own "on it" does not (identity inferred as a@x.com)
    senders = {e["sender"]: e["unread"] for e in r["by_sender"]}
    assert senders["anna"] == 1 and senders["ben"] == 1 and "a" not in senders
    assert [e["sender"] for e in r["by_sender"]][:2] == ["anna", "b"] or r["by_sender"][0]["latest_at"] >= r["by_sender"][-1]["latest_at"]
    latest = [e["latest_at"] for e in r["by_sender"]]
    assert latest == sorted(latest, reverse=True)  # the sender who wrote most recently comes first
    assert all(e["spaces"] for e in r["by_sender"]) and r["note"]


def test_mark_read_hides_a_space_until_something_new_arrives(tools):
    first = {s["id"] for s in tools("hub_webex_unread")["unread_spaces"]}
    assert "R1" in first
    assert tools("hub_webex_mark_read", space_ids=["R1"]) == {"marked_read": 1}
    after = {s["id"] for s in tools("hub_webex_unread")["unread_spaces"]}
    assert "R1" not in after and after == first - {"R1"}
    with SessionLocal() as db:  # the marker is remembered across calls
        assert db.get(ReadMarker, ("webex", "R1")).read_at == "2026-10-10T12:00:00.000Z"


def test_attention_finds_mentions_direct_messages_waiting_and_threads_waiting(tools):
    r = tools("hub_webex_attention")
    assert r["you"] == ["a@x.com"]
    assert [m["from"] for m in r["mentions"]] == ["b"] and r["mentions"][0]["space"] == "Team Alpha"  # found with mentionedPeople=me
    assert [d["space"] for d in r["direct_waiting"]] == ["Anna Smith"]  # Ben's chat ends with my reply: nothing waits
    assert r["direct_waiting"][0]["from_email"] == "anna@x.com"
    assert [t["space"] for t in r["threads"]] == ["Release threads"] and r["threads"][0]["from"] == "b"
    assert r["threads"][0]["thread_id"] == "T1"


def test_without_knowing_who_the_user_is_mentions_still_work_and_the_gap_is_explained(tools, monkeypatch):
    async def nobody(a, row):
        return {"emails": [], "inferred": True}

    monkeypatch.setattr(at, "identity", nobody)
    r = tools("hub_webex_attention")
    assert len(r["mentions"]) == 1 and r["direct_waiting"] == [] and r["threads"] == []
    assert "my_emails" in r["note"]


def test_a_configured_identity_wins_over_inference(client, tools, monkeypatch):
    row = client.app.state.registry.get("webex")
    monkeypatch.setattr(row, "config", {**row.config, "agent": {"my_emails": ["Anna@x.com"]}})
    a = at.WebexAdapter("webex", client.app.state.manager, row.config)
    assert client.portal.call(at.identity, a, row) == {"emails": ["anna@x.com"], "inferred": False}


def test_the_chat_agent_is_offered_the_hub_tools_and_read_only_ones_need_no_approval(client, webex):
    state = client.app.state
    _, index = agent.build_tools(state.manager, state.registry, {"webex"})
    names = {n.split("__", 1)[1]: e for n, e in index.items()}
    for t in ("hub_webex_find_space", "hub_webex_read_space", "hub_webex_unread", "hub_webex_mark_read", "hub_webex_attention"):
        assert t in names and names[t][2] is False and callable(names[t][3])  # no confirmation, a hub handler


def test_the_skills_only_mention_tools_that_exist(client, webex):
    offered = {t.name for t in at.provider(client.app.state.registry.get("webex"), client.app.state.manager)}
    mentioned = set()
    for k in skills.BUILTIN:
        mentioned |= set(re.findall(r"hub_webex_\w+", k["instructions"]))
    from app.core import agents
    mentioned |= set(re.findall(r"hub_webex_\w+", agents.WEBEX["instructions"]))
    assert mentioned and mentioned <= offered


def test_a_transient_webex_error_is_retried_and_a_failing_space_does_not_spoil_the_rest(monkeypatch):
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("[gateway-stream-failed] Channel is at capacity")
        return "fine"

    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda s: real_sleep(0))  # no real waiting in the test
    assert asyncio.run(at.retried(flaky)) == "fine" and calls["n"] == 3

    async def broken():
        raise RuntimeError("space was deleted")  # not transient: raised at once

    with pytest.raises(RuntimeError, match="deleted"):
        asyncio.run(at.retried(broken))


def test_one_unreadable_space_is_reported_not_fatal(tools, monkeypatch):
    real = at.read_since

    async def sometimes(a, sid, start, cap):
        if sid == "R1":
            raise RuntimeError("[gateway-stream-failed] boom")
        return await real(a, sid, start, cap)

    monkeypatch.setattr(at, "read_since", sometimes)
    r = tools("hub_webex_unread")
    assert r["failed_spaces"] == 1 and "R1" not in {s["id"] for s in r["unread_spaces"]} and r["unread_spaces"]
    assert "could not be read" in r["note"]


def test_a_slow_space_is_dropped_after_the_time_budget_and_the_rest_is_returned(tools, monkeypatch):
    real = at.read_since

    async def slow_for_r1(a, sid, start, cap):
        if sid == "R1":
            await asyncio.sleep(5)
        return await real(a, sid, start, cap)

    monkeypatch.setattr(at, "read_since", slow_for_r1)
    r = tools("hub_webex_unread", time_budget=1)
    ids = {s["id"] for s in r["unread_spaces"]}
    assert "R1" not in ids and ids and r["failed_spaces"] == 1 and "in time" in r["note"]


def test_the_attention_scan_returns_partial_results_when_time_runs_out(tools, monkeypatch):
    real = at.WebexAdapter.get_messages

    async def slow_for_r5(self, sid, limit, before, fresh):
        if sid == "R5":
            await asyncio.sleep(5)
        return await real(self, sid, limit, before, fresh)

    monkeypatch.setattr(at.WebexAdapter, "get_messages", slow_for_r5)
    r = tools("hub_webex_attention", time_budget=1)
    assert r["failed_spaces"] == 1 and r["direct_waiting"] == []  # Anna's chat was the slow one
    assert [m["from"] for m in r["mentions"]] == ["b"] and [t["space"] for t in r["threads"]] == ["Release threads"]


def test_without_the_memberships_permission_the_user_is_found_from_who_appears_in_their_direct_chats(client, tools, monkeypatch):
    async def denied(self, space_id):
        raise RuntimeError("[tool-execution-failed] Tool execution failed")

    monkeypatch.setattr(at.WebexAdapter, "members", denied)
    row = client.app.state.registry.get("webex")
    a = at.WebexAdapter("webex", client.app.state.manager, row.config)
    assert client.portal.call(at.identity, a, row) == {"emails": ["a@x.com"], "inferred": True}  # in both direct spaces; Anna and Ben in one each
    r = tools("hub_webex_attention")
    assert [d["space"] for d in r["direct_waiting"]] == ["Anna Smith"]  # so waiting-for-reply works without that permission


def test_a_failed_identity_lookup_is_not_remembered(client, tools, monkeypatch):
    row = client.app.state.registry.get("webex")
    a = at.WebexAdapter("webex", client.app.state.manager, row.config)

    async def down(a_):
        raise LookupError("session dropped")

    monkeypatch.setattr(at, "_infer_emails", down)
    assert client.portal.call(at.identity, a, row) == {"emails": [], "inferred": True}
    monkeypatch.undo()  # the connection is back: the next call must try again, not return the old "unknown"
    monkeypatch.setattr(at, "now", lambda: NOW)
    assert client.portal.call(at.identity, a, row)["emails"] == ["a@x.com"]


def test_a_dropped_connection_does_not_make_the_adapter_forget_the_tools_or_their_parameters():
    full = [{"name": "webex-search-spaces", "input_schema": {"properties": {}}},
            {"name": "webex-search-messages", "input_schema": {"properties": {"roomId": {}, "max": {}, "before": {}}}}]

    class Mgr:
        up, calls = True, []

        def tools(self, pid):
            return full if self.up else []

        async def call_tool(self, pid, tool, args):
            self.calls.append((tool, args))
            return {"is_error": False, "text": "", "json": {"messages": []}}

    m = Mgr()
    a = at.WebexAdapter("webex-dropped", m, {})
    asyncio.run(a.get_messages("R1", 10, None, True))  # a good connection: the tool list is remembered
    m.up = False  # the session drops
    asyncio.run(a.get_messages("R1", 10, "2026-10-10T00:00:00.000Z", True))
    tool, args = m.calls[-1]
    assert tool == "webex-search-messages" and args["before"] == "2026-10-10T00:00:00.000Z" and args["max"] == 10  # not silently dropped
