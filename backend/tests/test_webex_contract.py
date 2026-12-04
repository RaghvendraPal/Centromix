"""Drives the real Webex/plugin API through a fake MCP server, so typed responses are checked against real output
(a response that does not match its model would be a 500) and the shapes the UI relies on are pinned."""
import os

import pytest

PW = "correct-horse-battery"
FAKE = os.path.join(os.path.dirname(__file__), "fakes", "fake_webex_mcp.py")


@pytest.fixture(autouse=True)
def frozen_time(monkeypatch):
    """The fake server's messages are dated 2026-10-10; the mention search looks back from `now`."""
    from datetime import datetime, timezone
    from app.integrations.webex import agent_tools
    monkeypatch.setattr(agent_tools, "now", lambda: datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc))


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
    """Point the seeded Webex plugin at the fake MCP server."""
    orig = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "webex")["config"]
    client.put("/api/settings", headers=admin, json={"values": {"allow_stdio_from_ui": True}})  # the fake MCP is stdio
    r = client.put("/api/plugins/webex", headers=admin, json={"config": {
        "transport": "stdio", "command": "python", "args": [FAKE]}})
    assert r.status_code == 200 and r.json()["status"] == "ready", r.text
    yield r.json()
    client.put("/api/plugins/webex", headers=admin, json={"config": orig})
    client.delete("/api/settings/allow_stdio_from_ui", headers=admin)


def test_plugin_info_shape(client, admin, webex):
    p = next(x for x in client.get("/api/plugins", headers=admin).json() if x["id"] == "webex")
    assert {"id", "name", "enabled", "status", "tool_count", "menu", "config", "secret_names", "adapter"} <= set(p)
    assert p["status"] == "ready" and p["tool_count"] == 5
    assert [m["label"] for m in p["menu"]] == ["Spaces", "Mentions", "Summaries"]


def test_spaces_shape_and_filters(client, admin, webex):
    spaces = client.get("/api/webex/spaces", headers=admin).json()
    assert [s["title"] for s in spaces] == ["Anna Smith", "Team Alpha", "Ben Ortiz", "Release threads", "Random", "Busy room"]  # newest activity first
    assert all("mention_count" not in s for s in spaces), "plain listing must not carry a null mention_count column"
    mine = client.get("/api/webex/spaces", headers=admin, params={"mentions_only": True}).json()
    assert [(s["title"], s["mention_count"]) for s in mine] == [("Team Alpha", 1)]
    assert [s["title"] for s in client.get("/api/webex/spaces", headers=admin, params={"q": "rand"}).json()] == ["Random"]


def test_mentions_and_messages(client, admin, webex):
    groups = client.get("/api/webex/mentions", headers=admin).json()
    assert len(groups) == 1 and groups[0]["space"]["id"] == "R1"
    assert [m["id"] for m in groups[0]["messages"]] == ["M1"]
    msgs = client.get("/api/webex/spaces/R1/messages", headers=admin).json()
    assert [m["id"] for m in msgs] == ["M1", "M2"] and {"personEmail", "text", "created", "mentionedPeople"} <= set(msgs[0])


def test_send_needs_confirmation(client, admin, webex):
    r = client.post("/api/webex/spaces/R1/messages", headers=admin, json={"text": "hello"})
    assert r.status_code == 409 and r.json()["detail"]["needs_confirmation"] is True
    r = client.post("/api/webex/spaces/R1/messages", headers=admin, json={"text": "hello", "confirm": True})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_tools_list_keeps_absent_overrides_absent(client, admin, webex):
    """The UI treats a missing `enabled`/`confirm` as 'use the default'; typed responses must not turn that into null."""
    tools = client.get("/api/plugins/webex/tools", headers=admin).json()
    assert {t["name"] for t in tools} == {"webex_get_me", "webex_list_rooms", "webex_list_messages", "webex_create_message", "webex_get_membership"}
    assert all("enabled" not in t and "confirm" not in t for t in tools)
    assert all({"name", "description", "input_schema", "read_only", "destructive"} <= set(t) for t in tools)
    client.put("/api/plugins/webex/tools", headers=admin, json={"webex_create_message": {"enabled": False, "confirm": False}})  # a write defaults to confirm=True, so False is a real override
    tools = {t["name"]: t for t in client.get("/api/plugins/webex/tools", headers=admin).json()}
    assert tools["webex_create_message"]["enabled"] is False and tools["webex_create_message"]["confirm"] is False
    assert "enabled" not in tools["webex_list_rooms"]
    # values equal to the default are not stored, so defaults keep following the server's own read-only hints
    client.put("/api/plugins/webex/tools", headers=admin, json={"webex_list_rooms": {"enabled": True, "confirm": False}})  # a search already defaults to no approval
    assert "confirm" not in {t["name"]: t for t in client.get("/api/plugins/webex/tools", headers=admin).json()}["webex_list_rooms"]
    client.put("/api/plugins/webex/tools", headers=admin, json={})


def test_tool_call_confirmation_and_result_shape(client, admin, webex):
    # a search needs no approval (its name says it only reads), a write does
    r = client.post("/api/plugins/webex/tools/webex_list_rooms/call", headers=admin, json={})
    body = r.json()
    assert r.status_code == 200 and body["is_error"] is False and "json" in body and body["json"]["items"][0]["id"] == "R1"
    url = "/api/plugins/webex/tools/webex_create_message/call"
    assert client.post(url, headers=admin, json={"args": {"roomId": "R1", "markdown": "x"}}).status_code == 409  # a write pauses
    assert client.post(url, headers=admin, json={"args": {"roomId": "R1", "markdown": "x"}, "confirm": True}).status_code == 200


def test_user_role_sees_no_config_but_can_use_webex(client, admin, webex):
    client.put("/api/settings", headers=admin, json={"values": {"allow_registration": True}})
    u = client.post("/api/auth/register", json={"email": "viewer@example.com", "password": PW}).json()
    client.delete("/api/settings/allow_registration", headers=admin)
    p = next(x for x in client.get("/api/plugins", headers=hdr(u["access_token"])).json() if x["id"] == "webex")
    assert p["config"] == {} and p["secret_names"] == []
    assert client.get("/api/webex/spaces", headers=hdr(u["access_token"])).status_code == 200


# ---- a server without an identity tool (like the real one), and a session that dies --------------------
@pytest.fixture()
def webex_no_me(client, admin, webex):
    r = client.put("/api/plugins/webex", headers=admin, json={"config": {
        "transport": "stdio", "command": "python", "args": [FAKE, "--no-me"]}})
    assert r.status_code == 200 and r.json()["status"] == "ready", r.text
    yield
    client.put("/api/plugins/webex", headers=admin, json={"config": {"transport": "stdio", "command": "python", "args": [FAKE]}})


def test_mentions_work_without_an_identity_tool_because_webex_finds_them(client, admin, webex_no_me):
    r = client.get("/api/webex/mentions", headers=admin)
    assert r.status_code == 200 and [g["space"]["id"] for g in r.json()] == ["R1"]  # no more "cannot detect mentions"
    assert r.headers["x-checked-spaces"] and r.headers["x-failed-spaces"] == "0"
    mine = client.get("/api/webex/spaces", headers=admin, params={"mentions_only": True}).json()
    assert [(s["title"], s["mention_count"]) for s in mine] == [("Team Alpha", 1)]
    msgs = client.get("/api/webex/spaces/R1/messages", headers=admin, params={"mentions_only": True}).json()
    assert [m["id"] for m in msgs] == ["M1"]  # only the message that mentions the user, not the other one in that space
    assert len(client.get("/api/webex/spaces/R1/messages", headers=admin).json()) == 2  # the normal list is unchanged


def test_the_mention_window_and_limits(client, admin, webex):
    def groups(**p):
        return client.get("/api/webex/mentions", headers=admin, params=p)

    assert [g["space"]["id"] for g in groups().json()] == ["R1"]  # the default is one day; the mention is from 09:00 on the 10th, three hours before "now"
    assert [g["space"]["id"] for g in groups(hours=24).json()] == ["R1"]
    assert groups(hours=1).json() == []  # nothing in the last hour
    r = groups(hours=336, max_spaces=1)
    assert r.headers["x-checked-spaces"] == "1"  # only the most recently active group space was searched
    for bad in ({"hours": 0}, {"hours": 400}, {"max_spaces": 0}, {"max_spaces": 31}):
        assert groups(**bad).status_code == 422


def test_mentions_in_a_date_range(client, admin, webex):
    def groups(**p):
        return client.get("/api/webex/mentions", headers=admin, params=p)

    day = groups(start="2026-10-10T00:00:00Z", end="2026-10-10T23:59:59Z")  # the mention is at 09:00 that day
    assert [g["space"]["id"] for g in day.json()] == ["R1"] and day.status_code == 200
    assert groups(start="2026-10-10T00:00:00Z", end="2026-10-10T08:00:00Z").json() == []  # a range that ends before it
    assert groups(start="2026-10-10T09:30:00Z").json() == []  # a range that starts after it ("now" is 12:00)
    assert [g["space"]["id"] for g in groups(start="2026-10-09T00:00:00Z", hours=1).json()] == ["R1"]  # start wins over hours
    assert [g["space"]["id"] for g in groups(start="2026-10-10T08:59:00+00:00", end="2026-10-10T09:01:00+00:00").json()] == ["R1"]  # offsets are fine
    for bad, why in (({"start": "yesterday"}, "ISO 8601"), ({"start": "2026-10-10T12:00:00Z", "end": "2026-10-10T08:00:00Z"}, "before end"),
                     ({"start": "2026-08-01T00:00:00Z"}, "at most 31 days"), ({"start": "2026-10-10T00:00:00Z", "end": "nope"}, "ISO 8601")):
        r = groups(**bad)
        assert r.status_code == 422 and why in r.json()["detail"], (bad, r.text)
    assert [g["space"]["id"] for g in groups(start="2026-10-10T00:00:00Z", end="2030-01-01T00:00:00Z").json()] == ["R1"]  # an end in the future means now


def test_webex_pausing_or_failing_gives_a_clear_message_not_a_500(client, admin, webex, monkeypatch):
    import asyncio
    from app.integrations.webex.adapter import WebexAdapter
    from app.integrations.webex import agent_tools as at

    def failing(exc):
        async def boom(self):
            raise exc
        return boom

    for exc, status, words in ((RuntimeError("[gateway-circuit-open] Plugin gateway circuit breaker is open due to repeated failures."), 503, "paused our requests"),
                               (TimeoutError(), 502, "Webex did not answer"), (RuntimeError("[gateway-stream-failed] boom"), 502, "Webex did not answer")):
        monkeypatch.setattr(WebexAdapter, "list_spaces", failing(exc))
        for url, params in (("/api/webex/mentions", {}), ("/api/webex/mentions", {"start": "2026-10-07T00:00:00Z", "end": "2026-10-11T23:59:59Z"}),
                            ("/api/webex/spaces", {})):
            r = client.get(url, headers=admin, params=params)
            assert r.status_code == status and words in r.json()["detail"], (url, params, r.status_code, r.text)
    monkeypatch.undo()
    monkeypatch.setattr(at, "now", lambda: __import__("datetime").datetime(2026, 10, 10, 12, 0, tzinfo=__import__("datetime").timezone.utc))


def test_an_open_circuit_breaker_is_not_hammered_and_is_reported_as_paused(client, admin, webex, monkeypatch):
    import asyncio
    from app.integrations.webex.adapter import WebexAdapter
    from app.integrations.webex import agent_tools as at

    calls = []

    async def paused(self, args):
        calls.append(args["roomId"])
        raise RuntimeError("[gateway-circuit-open] Plugin gateway circuit breaker is open due to repeated failures. Please retry later.")

    monkeypatch.setattr(WebexAdapter, "raw_messages", paused)
    r = client.get("/api/webex/mentions", headers=admin, params={"hours": 336})
    assert r.status_code == 503 and "paused our requests" in r.json()["detail"]
    assert len(calls) <= 3  # once it said stop, the other spaces were not asked (a retry would have made it 9+)

    async def count():
        n = {"n": 0}

        async def fn():
            n["n"] += 1
            raise RuntimeError("circuit breaker is open")

        try:
            await at.retried(fn)
        except at.GatewayPaused:
            return n["n"]

    assert asyncio.run(count()) == 1  # no retry at all for an open breaker


def test_mentions_are_listed_newest_space_first_and_a_slow_space_does_not_block_the_rest():
    import asyncio
    from app.integrations.webex import agent_tools as at

    class A:
        async def raw_messages(self, args):
            if args["roomId"] == "slow":
                await asyncio.sleep(5)
            return [{"id": args["roomId"], "created": {"old": "2026-10-09T10:00:00.000Z", "new": "2026-10-10T10:00:00.000Z"}.get(args["roomId"], "2026-10-10T08:00:00.000Z")}]

    spaces = [{"id": i, "type": "group", "title": i, "lastActivity": "2026-10-10T10:00:00.000Z"} for i in ("old", "new", "slow")]
    groups, failed, checked = asyncio.run(at.mention_groups(A(), spaces, "2026-10-01T00:00:00.000Z", 25, budget=0.5))
    assert [g["space"]["id"] for g in groups] == ["new", "old"] and failed == 1 and checked == 3
    # direct spaces are not searched (a mention is a group thing), and old spaces are skipped
    only = asyncio.run(at.mention_groups(A(), [{"id": "d", "type": "direct", "title": "d", "lastActivity": "2026-10-10T10:00:00.000Z"}], "2026-10-01T00:00:00.000Z"))
    assert only == ([], 0, 0)


def test_summaries_do_not_fail_just_because_mentions_cannot_be_detected(client, admin, webex_no_me):
    r = client.post("/api/webex/summaries", headers=admin, json={})
    # no LLM key is configured in the tests: 503 means we got past the identity step (it used to be a 500)
    assert r.status_code == 503 and "needs API key" in r.json()["detail"]


def _kill_mcp_server():
    import os
    import signal
    killed = 0
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            if b"fake_webex_mcp.py" in open(f"/proc/{pid}/cmdline", "rb").read():
                os.kill(int(pid), signal.SIGKILL)
                killed += 1
        except OSError:
            pass
    return killed


def test_a_dead_mcp_session_is_reconnected_transparently(client, admin, webex):
    assert client.get("/api/webex/spaces", headers=admin).status_code == 200
    assert _kill_mcp_server() >= 1  # the MCP server process dies under the app
    import time
    time.sleep(0.5)
    r = client.get("/api/webex/spaces/R1/messages", headers=admin, params={"limit": 5})  # not cached: needs a live call
    assert r.status_code == 200 and len(r.json()) == 2, r.text
    assert next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "webex")["status"] == "ready"


# ---- paged chat -------------------------------------------------------------------------------------
def _pages(client, admin, room, size):
    """Walk the whole conversation page by page, exactly as the UI does (newest page first, then `before`)."""
    pages, before = [], None
    for _ in range(20):
        params = {"limit": size, **({"before": before} if before else {})}
        r = client.get(f"/api/webex/spaces/{room}/messages", headers=admin, params=params)
        assert r.status_code == 200, r.text
        page = r.json()
        if not page:
            break
        pages.append(page)
        if len(page) < size:
            break
        before = page[0]["created"]  # oldest message of this page is the cursor for the next, older, one
    return pages


def test_conversation_is_paged_newest_first_without_gaps_or_overlap(client, admin, webex):
    pages = _pages(client, admin, "R3", 3)
    assert [len(p) for p in pages] == [3, 3, 1]  # 7 messages: 3 + 3 + the last 1 (shorter page = last page)
    # page 1 is the NEWEST three, shown oldest to newest within the page
    assert [m["text"] for m in pages[0]] == ["msg 5", "msg 6", "msg 7"]
    assert [m["text"] for m in pages[1]] == ["msg 2", "msg 3", "msg 4"] and [m["text"] for m in pages[2]] == ["msg 1"]
    everything = [m["id"] for page in pages for m in page]
    assert len(everything) == len(set(everything)) == 7  # no overlap, nothing missing
    for page in pages:
        assert [m["created"] for m in page] == sorted(m["created"] for m in page)  # each page reads top to bottom


def test_page_size_exact_multiple_ends_with_an_empty_page(client, admin, webex):
    r = client.get("/api/webex/spaces/R3/messages", headers=admin, params={"limit": 7})
    assert len(r.json()) == 7
    r = client.get("/api/webex/spaces/R3/messages", headers=admin, params={"limit": 7, "before": r.json()[0]["created"]})
    assert r.status_code == 200 and r.json() == []


def test_paging_parameters_are_validated(client, admin, webex):
    url = "/api/webex/spaces/R3/messages"
    assert client.get(url, headers=admin, params={"before": "yesterday"}).status_code == 422
    assert client.get(url, headers=admin, params={"before": "2026-13-45T99:00:00Z"}).status_code == 422
    for bad in (0, -5, 201):
        assert client.get(url, headers=admin, params={"limit": bad}).status_code == 422
    assert client.get(url, headers=admin, params={"before": "2026-10-10T04:00:00Z"}).status_code == 200  # a trailing Z is fine


def test_fresh_bypasses_the_short_cache(client, admin, webex):
    url = "/api/webex/spaces/R3/messages"
    first = client.get(url, headers=admin, params={"limit": 2}).json()
    again = client.get(url, headers=admin, params={"limit": 2, "fresh": True}).json()
    assert first == again and [m["text"] for m in again] == ["msg 6", "msg 7"]


@pytest.fixture()
def webex_no_cursor(client, admin, webex):
    r = client.put("/api/plugins/webex", headers=admin, json={"config": {
        "transport": "stdio", "command": "python", "args": [FAKE, "--no-before"]}})
    assert r.status_code == 200 and r.json()["status"] == "ready", r.text
    yield
    client.put("/api/plugins/webex", headers=admin, json={"config": {"transport": "stdio", "command": "python", "args": [FAKE]}})


def test_a_server_without_a_cursor_says_so_instead_of_repeating_page_one(client, admin, webex_no_cursor):
    url = "/api/webex/spaces/R3/messages"
    assert client.get(url, headers=admin, params={"limit": 3}).status_code == 200  # the first page still works
    r = client.get(url, headers=admin, params={"limit": 3, "before": "2026-10-10T05:00:00Z"})
    assert r.status_code == 501 and "cannot return older messages" in r.json()["detail"]


def test_the_status_heals_by_itself_after_the_server_dies(client, admin, webex):
    """No user request at all: the background supervisor notices the dead session and reconnects."""
    import time
    assert next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "webex")["status"] == "ready"
    assert _kill_mcp_server() >= 1
    seen_down, deadline = False, time.time() + 20
    status = "ready"
    while time.time() < deadline:
        status = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "webex")["status"]
        seen_down = seen_down or status != "ready"
        if seen_down and status == "ready":
            break
        time.sleep(0.2)
    assert status == "ready", f"still {status} after 20 s"


# ---- paged space list ---------------------------------------------------------------------------------
def test_spaces_can_be_paged_and_report_the_total(client, admin, webex):
    names = lambda r: [s["title"] for s in r.json()]  # noqa: E731
    r = client.get("/api/webex/spaces", headers=admin)  # no limit: everything, as before
    assert names(r) == ["Anna Smith", "Team Alpha", "Ben Ortiz", "Release threads", "Random", "Busy room"] and r.headers["x-total-count"] == "6"
    r = client.get("/api/webex/spaces", headers=admin, params={"limit": 4})
    assert names(r) == ["Anna Smith", "Team Alpha", "Ben Ortiz", "Release threads"] and r.headers["x-total-count"] == "6"
    r = client.get("/api/webex/spaces", headers=admin, params={"limit": 4, "offset": 4})
    assert names(r) == ["Random", "Busy room"] and r.headers["x-total-count"] == "6"
    r = client.get("/api/webex/spaces", headers=admin, params={"limit": 4, "offset": 8})
    assert r.status_code == 200 and r.json() == [] and r.headers["x-total-count"] == "6"  # past the end: empty, not an error


def test_the_total_counts_the_filtered_list_not_the_page(client, admin, webex):
    r = client.get("/api/webex/spaces", headers=admin, params={"q": "r", "limit": 1})  # Random, Busy room? (title contains r)
    matches = [s["title"] for s in client.get("/api/webex/spaces", headers=admin, params={"q": "r"}).json()]
    assert r.headers["x-total-count"] == str(len(matches)) and len(r.json()) == 1
    r = client.get("/api/webex/spaces", headers=admin, params={"q": "no-such-space", "limit": 50})
    assert r.json() == [] and r.headers["x-total-count"] == "0"


def test_space_paging_parameters_are_validated(client, admin, webex):
    for bad in ({"limit": 0}, {"limit": 501}, {"offset": -1}):
        assert client.get("/api/webex/spaces", headers=admin, params=bad).status_code == 422


def test_replies_carry_their_parent_id_in_the_conversation(client, admin, webex):
    msgs = client.get("/api/webex/spaces/R4/messages", headers=admin).json()
    assert {m["id"]: m["parentId"] for m in msgs} == {"T1": "", "T2": "T1", "T4": "", "T3": "T1"}


def test_a_thread_is_the_parent_plus_its_replies_oldest_first(client, admin, webex):
    r = client.get("/api/webex/spaces/R4/threads/T1", headers=admin)
    assert r.status_code == 200, r.text
    t = r.json()
    assert t["parent"]["id"] == "T1" and t["parent"]["text"] == "release plan?"
    assert [m["id"] for m in t["replies"]] == ["T2", "T3"] and all(m["parentId"] == "T1" for m in t["replies"])
    assert t["truncated"] is False


def test_a_message_without_replies_has_an_empty_thread(client, admin, webex):
    t = client.get("/api/webex/spaces/R4/threads/T4", headers=admin).json()
    assert t["parent"]["id"] == "T4" and t["replies"] == []


def test_replying_in_a_thread_needs_confirmation_and_passes_the_parent(client, admin, webex):
    body = {"text": "ok", "parent_id": "T1"}
    assert client.post("/api/webex/spaces/R4/messages", headers=admin, json=body).status_code == 409
    r = client.post("/api/webex/spaces/R4/messages", headers=admin, json={**body, "confirm": True})
    assert r.status_code == 200 and "T1" in str(r.json())
