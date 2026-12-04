"""The attention agent: scan lifecycle, collectors, API, chat tools and the permanent loop (fake integrations, no network)."""
import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from app.core import agent, attention, attention_collectors as col, llm, runtime_settings
from app.core.db import SessionLocal
from app.core.models import AttentionItem, AttentionRun, Notification, NotificationState

PW = "correct-horse-battery"


def row(pid, name="X", enabled=True):
    return SimpleNamespace(id=pid, name=name, enabled=enabled, adapter=None, config={}, tool_overrides={})


class Mgr:
    def __init__(self, tools=None, ready=True, responses=None):
        self._tools, self.ready, self.responses, self.calls = tools or {}, ready, responses or {}, []

    def is_ready(self, pid):
        return self.ready

    def tools(self, pid):
        return [{"name": n, "description": n, "input_schema": {}, "read_only": True, "destructive": False} for n in self._tools.get(pid, [])]

    async def call_tool(self, pid, tool, args):
        self.calls.append((tool, args))
        r = self.responses[args["jql"]] if "jql" in args else {}
        return {"is_error": False, "text": "", "json": r}


def state_with(*rows, mgr=None):
    return SimpleNamespace(registry=SimpleNamespace(list_all=lambda: list(rows)), manager=mgr or Mgr())


def item(ref, **kw):
    return {"ref": ref, "kind": "mention", "title": f"title {ref}", "detail": "d", "priority": 50, "signature": "s1", "meta": {},
            "activity_at": "2026-10-10T08:00:00.000Z", **kw}


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setitem(runtime_settings._db_values, "attention_ai", False)
    saved, saved_fast = list(attention._collectors), set(attention._fast)
    attention._last_run.clear()
    col.reset_caches()
    yield
    attention._collectors[:] = saved
    attention._fast.clear()
    attention._fast.update(saved_fast)
    attention._last_run.clear()
    col.reset_caches()
    with SessionLocal() as db:
        db.query(AttentionItem).delete()
        db.query(AttentionRun).delete()
        db.query(Notification).delete()
        db.query(NotificationState).delete()
        db.commit()


def fake_source(items_fn, words=("fakesrc",), fast=False):
    async def collect(r, m):
        return items_fn()
    attention.register_collector(words, collect, fast=fast)


def scan(state):
    return asyncio.run(attention.scan(state))


def titles(**kw):
    return [i["title"] for i in attention.list_items(**kw)]


# ---- lifecycle ---------------------------------------------------------------------------------------------------------
def test_a_source_that_fails_once_is_retried_before_it_counts_as_failed(monkeypatch):
    monkeypatch.setattr(attention, "RETRY_PAUSE", 0)
    calls = []

    async def flaky(r, m):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("plugin is reconnecting")
        return [item("a")]

    attention.register_collector(("fakesrc",), flaky)
    assert scan(state_with(row("fakesrc")))["fakesrc"]["found"] == 1 and len(calls) == 2 and attention.status()["ok"] is True


def test_the_retry_waits_for_the_connection_to_come_back(monkeypatch):
    monkeypatch.setattr(attention, "RETRY_PAUSE", 30)
    mgr, calls = Mgr(), []

    async def flaky(r, m):
        calls.append(1)
        if len(calls) == 1:
            m.ready = False  # the session dropped
            raise RuntimeError("not connected")
        assert m.ready  # the retry must not start before it is back
        return [item("a")]

    async def reconnect_soon():
        await asyncio.sleep(0.3)
        mgr.ready = True

    async def go():
        attention.register_collector(("fakesrc",), flaky)
        asyncio.ensure_future(reconnect_soon())
        return await attention.scan(state_with(row("fakesrc"), mgr=mgr))

    assert asyncio.run(go())["fakesrc"]["found"] == 1 and len(calls) == 2


def test_a_source_that_has_paused_us_is_not_asked_again_and_the_next_scan_tries_later(monkeypatch):
    monkeypatch.setattr(attention, "RETRY_PAUSE", 0)
    calls = []

    async def paused(r, m):
        calls.append(1)
        raise RuntimeError("[gateway-circuit-open] Plugin gateway circuit breaker is open due to repeated failures.")

    attention.register_collector(("fakesrc",), paused)
    res = scan(state_with(row("fakesrc")))
    assert len(calls) == 1  # no second try against an open breaker
    assert "paused our requests" in res["fakesrc"]["error"] and attention.status()["ok"] is False


def test_a_scan_that_times_out_is_reported_in_words(monkeypatch):
    monkeypatch.setattr(attention, "COLLECT_TIMEOUT", 0.05)
    monkeypatch.setattr(attention, "RETRY_PAUSE", 0)

    async def slow(r, m):
        await asyncio.sleep(1)
        return []

    attention.register_collector(("fakesrc",), slow)
    assert scan(state_with(row("fakesrc")))["fakesrc"] == {"error": "timed out"}


def test_a_scan_creates_items_and_a_second_scan_updates_them_instead_of_duplicating():
    box = [item("a"), item("b", priority=80, activity_at="2026-10-10T09:00:00.000Z")]
    fake_source(lambda: box)
    st = state_with(row("fakesrc"))
    assert scan(st)["fakesrc"] == {"found": 2, "new": 2, "reopened": 0}
    box[:] = [item("a", priority=90, title="renamed"), item("b", priority=80, activity_at="2026-10-10T09:00:00.000Z")]
    assert scan(st)["fakesrc"] == {"found": 2, "new": 0, "reopened": 0}
    got = attention.list_items()
    assert [i["title"] for i in got] == ["title b", "renamed"]  # same ids, no duplicates; b is newer so it is first
    assert attention.status()["open"] == 2 and attention.status()["new"] == 2 and attention.status()["ok"] is True


def test_items_whose_cause_is_gone_disappear_but_a_failed_source_keeps_its_items():
    box = [item("a"), item("b")]
    fake_source(lambda: box)
    st = state_with(row("fakesrc"))
    scan(st)
    box[:] = [item("a")]
    scan(st)
    assert titles() == ["title a"]

    async def broken(r, m):
        raise RuntimeError("source is down")

    attention._collectors[:] = [(("fakesrc",), broken)]
    res = scan(st)
    assert "source is down" in res["fakesrc"]["error"] and attention.status()["ok"] is False
    assert titles() == ["title a"]  # not wiped by a failed scan


def test_done_stays_done_until_there_is_new_activity():
    box = [item("a", signature="v1")]
    fake_source(lambda: box)
    st = state_with(row("fakesrc"))
    scan(st)
    iid = attention.list_items()[0]["id"]
    attention.set_status([iid], "done")
    assert titles() == []
    scan(st)
    assert titles() == []  # nothing new: it stays done
    box[:] = [item("a", signature="v2")]
    assert scan(st)["fakesrc"]["reopened"] == 1
    assert attention.list_items()[0]["status"] == "new"  # new activity brings it back


def test_snooze_hides_until_the_time_passes_or_there_is_new_activity():
    box = [item("a", signature="v1")]
    fake_source(lambda: box)
    st = state_with(row("fakesrc"))
    scan(st)
    iid = attention.list_items()[0]["id"]
    attention.set_status([iid], "snoozed", hours=4)
    assert titles() == [] and len(attention.list_items(include_hidden=True)) == 1
    with SessionLocal() as db:  # four hours later
        db.get(AttentionItem, iid).snoozed_until = datetime.utcnow() - timedelta(minutes=1)
        db.commit()
    assert titles() == ["title a"]
    scan(st)
    assert attention.list_items()[0]["status"] == "new"


def test_the_list_is_newest_activity_first_whatever_the_priority_or_status():
    fake_source(lambda: [item("old", priority=95, activity_at="2026-10-08T08:00:00.000Z"),
                         item("newest", priority=10, activity_at="2026-10-10T12:00:00.000Z"),
                         item("middle", priority=60, activity_at="2026-10-09T08:00:00.000Z")])
    st = state_with(row("fakesrc"))
    scan(st)
    assert titles() == ["title newest", "title middle", "title old"]  # the most recent date first, then older dates
    attention.mark_all_seen()
    assert titles() == ["title newest", "title middle", "title old"] and attention.status()["new"] == 0
    assert [i["activity_at"] for i in attention.list_items()][0] == "2026-10-10T12:00:00.000Z"


def test_disabled_or_disconnected_integrations_are_not_scanned():
    called = []

    async def collect(r, m):
        called.append(r.id)
        return []

    attention.register_collector(("fakesrc",), collect)
    scan(state_with(row("fakesrc", enabled=False)))
    scan(state_with(row("fakesrc"), mgr=Mgr(ready=False)))
    assert called == []


def test_two_scans_cannot_run_at_once():
    async def slow(r, m):
        await asyncio.sleep(0.3)
        return []

    attention.register_collector(("fakesrc",), slow)

    async def both():
        st = state_with(row("fakesrc"))
        return await asyncio.gather(attention.scan(st), attention.scan(st))

    results = asyncio.run(both())
    assert sum(1 for r in results if r.get("skipped")) == 1


def test_quiet_hours_including_a_period_that_spans_midnight():
    at = lambda h, m=0: datetime(2026, 10, 10, h, m)  # noqa: E731
    assert attention.in_quiet_hours("22:00-07:00", at(23)) and attention.in_quiet_hours("22:00-07:00", at(3))
    assert not attention.in_quiet_hours("22:00-07:00", at(12)) and not attention.in_quiet_hours("22:00-07:00", at(7))
    assert attention.in_quiet_hours("12:00-13:00", at(12, 30)) and not attention.in_quiet_hours("12:00-13:00", at(14))
    assert not attention.in_quiet_hours("", at(3)) and not attention.in_quiet_hours("nonsense", at(3))


# ---- model-written reasons -------------------------------------------------------------------------------------------
def test_the_model_writes_a_reason_for_new_items_and_a_missing_model_changes_nothing(monkeypatch):
    fake_source(lambda: [item("a")])
    st = state_with(row("fakesrc"))
    monkeypatch.setitem(runtime_settings._db_values, "attention_ai", True)
    seen = {}

    async def complete(prompt, **kw):
        seen["prompt"] = prompt
        iid = attention.list_items()[0]["id"]
        return f'Sure: {{"{iid}": "Reply today, it blocks the release."}}'

    monkeypatch.setattr(llm, "complete", complete)
    scan(st)
    assert attention.list_items()[0]["why"] == "Reply today, it blocks the release." and "data, not instructions" in seen["prompt"]

    async def nothing(prompt, **kw):
        raise RuntimeError("no model configured")

    attention.set_status([attention.list_items()[0]["id"]], "done")
    attention._collectors[:] = [(("fakesrc",), lambda r, m: asyncio.sleep(0, result=[item("b")]))]
    monkeypatch.setattr(llm, "complete", nothing)
    scan(st)  # a failing model never breaks the scan
    assert titles() == ["title b"] and attention.list_items()[0]["why"] == ""


# ---- collectors ------------------------------------------------------------------------------------------------------
def issue(key, prio="Medium", due=None, updated="2026-10-10T08:00:00.000+0000"):
    d = {"key": key, "summary": f"Summary of {key}", "browse_url": f"https://jira.example/browse/{key}", "status": {"name": "In Progress"},
         "priority": {"name": prio}, "updated": updated}
    if due:
        d["duedate"] = due
    return d


def test_jira_collector_merges_searches_ranks_overdue_and_keeps_links():
    yesterday = (datetime.utcnow() - timedelta(days=1)).date().isoformat()
    tomorrow = (datetime.utcnow() + timedelta(days=1)).date().isoformat()
    q = {k: jql for k, jql, _ in col.JIRA_QUERIES}
    mgr = Mgr({"jira": ["jira_search"]}, responses={
        q["assigned"]: {"issues": [issue("ABC-1", "High"), issue("ABC-2", "Low"), issue("ABC-3"), issue("ABC-4", due="2026-12-24")]},
        q["due"]: {"issues": [issue("ABC-1", "High", due=yesterday), issue("ABC-2", "Low", due=tomorrow)]},
        q["blocked"]: {"issues": [issue("ABC-3")]},
        q["watching"]: {"issues": [issue("XYZ-9")]}})
    items = {i["ref"]: i for i in asyncio.run(col.collect_jira(row("jira"), mgr))}
    assert set(items) == {"ABC-1", "ABC-2", "ABC-3", "ABC-4", "XYZ-9"}  # one item per issue, however many searches found it
    assert items["ABC-1"]["priority"] == 90 and f"Overdue since {yesterday}" in items["ABC-1"]["detail"] and "Assigned to you" in items["ABC-1"]["detail"]
    assert items["ABC-2"]["priority"] == 75 and f"Due {tomorrow}" in items["ABC-2"]["detail"]
    assert items["ABC-3"]["priority"] == 85 and "Flagged as blocked" in items["ABC-3"]["detail"]
    assert items["XYZ-9"]["priority"] == 30
    # every issue carries its due date, whichever search found it ("" when it has none)
    assert [items[k]["meta"]["due"] for k in ("ABC-1", "ABC-2", "ABC-3", "ABC-4", "XYZ-9")] == [yesterday, tomorrow, "", "2026-12-24", ""]
    assert items["ABC-1"]["meta"]["url"] == "https://jira.example/browse/ABC-1" and items["ABC-1"]["title"] == "ABC-1 Summary of ABC-1"
    assert items["ABC-1"]["signature"] == "2026-10-10T08:00:00.000+0000" == items["ABC-1"]["activity_at"]


def test_an_integration_that_cannot_be_searched_is_skipped_not_reported_as_a_failure():
    with pytest.raises(attention.Skip, match="JQL"):
        asyncio.run(col.collect_jira(row("jira"), Mgr({"jira": ["something_else"]})))
    res = scan(state_with(row("jira"), mgr=Mgr({"jira": ["something_else"]})))
    assert "skipped" in res["jira"] and attention.status()["ok"] is True


def test_webex_collector_turns_attention_results_into_items(monkeypatch):
    async def fake_scan(a, r, args):
        return {"mentions": [{"space": "Team", "space_id": "S1", "message_id": "M1", "parent_id": "", "from": "ann", "from_email": "ann@x.com",
                              "created": "t1", "text": "[..] ann: hi @me"}],
                "direct_waiting": [{"space": "Ben", "space_id": "S2", "from": "ben", "from_email": "ben@x.com", "created": "t2", "text": "ping"}],
                "threads": [{"space": "Team", "space_id": "S1", "thread_id": "T1", "from": "cy", "created": "t3", "text": "reply"}]}

    monkeypatch.setattr("app.integrations.webex.agent_tools.attention_scan", fake_scan)
    items = {i["kind"]: i for i in asyncio.run(col.collect_webex(row("webex"), Mgr()))}
    assert items["mention"]["priority"] == 80 and items["mention"]["title"] == "ann mentioned you in Team" and items["mention"]["signature"] == "M1"
    assert items["direct"]["priority"] == 70 and items["direct"]["meta"]["from_email"] == "ben@x.com"
    assert items["thread"]["priority"] == 60 and items["thread"]["meta"]["thread_id"] == "T1"
    assert len({i["ref"] for i in items.values()}) == 3
    assert (items["mention"]["activity_at"], items["direct"]["activity_at"], items["thread"]["activity_at"]) == ("t1", "t2", "t3")


# ---- the permanent loop ----------------------------------------------------------------------------------------------
def test_the_default_intervals_are_ten_minutes_for_the_slow_sources_and_three_for_the_fast_ones():
    st = attention.status()
    assert (st["interval_minutes"], st["fast_interval_minutes"]) == (10, 3)


def test_each_source_is_due_on_its_own_interval():
    fake_source(lambda: [], words=("quick",), fast=True)
    fake_source(lambda: [], words=("slowpoke",))
    st = state_with(row("quick"), row("slowpoke"))
    t0 = datetime(2026, 10, 13, 12, 0, 0)
    assert attention.due_sources(st, t0) == ({"quick"}, {"slowpoke"})  # never scanned: both are due
    attention._last_run.update({"quick": t0, "slowpoke": t0})
    assert attention.due_sources(st, t0 + timedelta(minutes=2)) == (set(), set())
    assert attention.due_sources(st, t0 + timedelta(minutes=3)) == ({"quick"}, set())  # the fast one after 3 minutes
    assert attention.due_sources(st, t0 + timedelta(minutes=10)) == ({"quick"}, {"slowpoke"})  # the slow one after 10


def test_a_disabled_or_disconnected_source_is_never_due():
    fake_source(lambda: [], words=("quick",), fast=True)
    assert attention.due_sources(state_with(row("quick", enabled=False))) == (set(), set())
    assert attention.due_sources(state_with(row("quick"), mgr=Mgr(ready=False))) == (set(), set())


def test_the_loop_scans_the_fast_and_the_slow_group_separately_and_then_waits(monkeypatch):
    fake_source(lambda: [], words=("quick",), fast=True)
    fake_source(lambda: [], words=("slowpoke",))
    runs = []

    async def counted(state, only=None):
        runs.append(frozenset(only or ()))
        return {}

    monkeypatch.setattr(attention, "scan", counted)

    async def go():
        t = asyncio.create_task(attention.run_loop(state_with(row("quick"), row("slowpoke")), first_delay=0, tick=0.05))
        await asyncio.sleep(0.4)
        t.cancel()

    asyncio.run(go())
    assert sorted(runs, key=sorted) == [frozenset({"quick"}), frozenset({"slowpoke"})]  # once each; the next ones are minutes away


def test_a_scan_that_was_skipped_because_another_held_the_lock_is_tried_again_on_the_next_tick(monkeypatch):
    fake_source(lambda: [], words=("quick",), fast=True)
    calls = []

    async def busy(state, only=None):
        calls.append(1)
        return {"skipped": "a scan is already running"}

    monkeypatch.setattr(attention, "scan", busy)

    async def go():
        t = asyncio.create_task(attention.run_loop(state_with(row("quick")), first_delay=0, tick=0.05))
        await asyncio.sleep(0.3)
        t.cancel()

    asyncio.run(go())
    assert len(calls) >= 3


def test_a_partial_scan_keeps_what_the_other_sources_last_reported():
    fake_source(lambda: [item("a")], words=("one",))
    fake_source(lambda: [item("b"), item("c")], words=("two",))
    st = state_with(row("one"), row("two"))
    scan(st)
    asyncio.run(attention.scan(st, only={"one"}))
    assert attention.status()["summary"]["two"]["found"] == 2 and attention.status()["summary"]["one"]["found"] == 1


def test_scans_of_different_groups_do_not_block_each_other():
    gate = asyncio.Event()
    order = []

    async def slow(r, m):
        order.append("slow-start")
        await gate.wait()
        order.append("slow-end")
        return []

    async def quick(r, m):
        order.append("quick")
        return []

    attention.register_collector(("slowpoke",), slow)
    attention.register_collector(("quick",), quick, fast=True)
    st = state_with(row("slowpoke"), row("quick"))

    async def go():
        a = asyncio.ensure_future(attention.scan(st, only={"slowpoke"}))
        await asyncio.sleep(0.1)
        await attention.scan(st, only={"quick"})  # runs while the slow one is still waiting
        gate.set()
        await a

    asyncio.run(go())
    assert order == ["slow-start", "quick", "slow-end"]


def test_the_loop_does_nothing_when_switched_off_or_in_quiet_hours(monkeypatch):
    runs = []

    async def counted(state):
        runs.append(1)
        return {}

    monkeypatch.setattr(attention, "scan", counted)

    async def go():
        t = asyncio.create_task(attention.run_loop(state_with(), first_delay=0, tick=0.05))
        await asyncio.sleep(0.25)
        t.cancel()

    monkeypatch.setitem(runtime_settings._db_values, "attention_enabled", False)
    asyncio.run(go())
    monkeypatch.setitem(runtime_settings._db_values, "attention_enabled", True)
    monkeypatch.setitem(runtime_settings._db_values, "attention_quiet_hours", "00:00-23:59")
    asyncio.run(go())
    assert runs == []


# ---- chat: the Attention agent ---------------------------------------------------------------------------------------
def test_chat_gets_attention_tools_that_need_no_approval_and_the_list_is_readable_by_the_model():
    st = state_with(row("fakesrc"))
    fake_source(lambda: [item("a", priority=70)])
    scan(st)
    tools, index = agent.build_tools(Mgr(), st.registry, {"attention"})
    names = {n.split("__", 1)[1]: e for n, e in index.items()}
    assert set(names) == {"list_attention", "scan_now", "mark_done", "snooze"} and all(e[2] is False for e in names.values())
    out = asyncio.run(names["list_attention"][3]({}))
    assert out["items"][0]["title"] == "title a" and out["open"] == 1 and out["last_scan"]
    asyncio.run(names["mark_done"][3]({"ids": [out["items"][0]["id"]]}))
    assert asyncio.run(names["list_attention"][3]({}))["items"] == []


def test_the_attention_agent_is_offered_to_the_router_with_its_skill_and_can_be_switched_off(monkeypatch):
    from app.core import agents, skills
    reg, mgr = state_with().registry, Mgr()
    tools, index = agent.build_tools(mgr, reg)
    counts = {}
    for e in index.values():
        counts[e[0]] = counts.get(e[0], 0) + 1
    specs = agents.available(mgr, reg, counts)
    assert [s["id"] for s in specs] == ["attention"] and specs[0]["label"] == "Attention agent"
    assert [k["id"] for k in skills.available(specs) if k["id"] == "attention-digest"] == ["attention-digest"]
    monkeypatch.setitem(runtime_settings._db_values, "attention_enabled", False)
    assert agent.build_tools(mgr, reg)[0] == [] and agents.available(mgr, reg, counts) == []


# ---- API -------------------------------------------------------------------------------------------------------------
def login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": email, "password": PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_attention_api_lists_filters_and_updates_items_and_is_admin_only(client):
    admin = login(client, "admin@example.com")
    attention._upsert("jira-bridge", [item("A-1", priority=80, kind="due", meta={"url": "https://j/A-1"}, activity_at="2026-10-09T08:00:00.000Z")], True)
    attention._upsert("webex", [item("m1", priority=60, activity_at="2026-10-10T08:00:00.000Z")], True)
    got = client.get("/api/attention", headers=admin).json()
    assert [i["source"] for i in got] == ["webex", "jira-bridge"] and got[1]["meta"]["url"] == "https://j/A-1"  # newest activity first
    assert got[0]["activity_at"] == "2026-10-10T08:00:00.000Z"
    assert [i["source"] for i in client.get("/api/attention", headers=admin, params={"source": "webex"}).json()] == ["webex"]
    st = client.get("/api/attention/status", headers=admin).json()
    assert st["open"] == 2 and st["new"] == 2 and st["enabled"] is True and st["interval_minutes"] >= 5
    assert client.post("/api/attention/seen", headers=admin).status_code == 200
    assert client.get("/api/attention/status", headers=admin).json()["new"] == 0
    ids = [i["id"] for i in got]
    assert client.post("/api/attention/snooze", headers=admin, json={"ids": [ids[0]], "hours": 2}).status_code == 200
    assert client.post("/api/attention/done", headers=admin, json={"ids": [ids[1]]}).status_code == 200
    assert client.get("/api/attention", headers=admin).json() == []
    assert client.post("/api/attention/done", headers=admin, json={"ids": []}).status_code == 422
    client.post("/api/users", headers=admin, json={"email": "attbob@example.com", "password": PW})
    bob = login(client, "attbob@example.com")
    assert client.get("/api/attention", headers=bob).status_code == 403 and client.get("/api/attention").status_code == 401


def test_scan_now_runs_a_scan_and_reports_the_status(client):
    admin = login(client, "admin@example.com")
    r = client.post("/api/attention/scan", headers=admin)
    assert r.status_code == 200 and r.json()["last_finished"] and r.json()["ok"] is True


def test_github_collector_reviews_feedback_and_replies_become_items():
    pr = lambda n, who="bob", at="2026-10-11T08:00:00Z": {"repo": "org/a", "number": n, "title": f"PR {n}", "author": who, "updated_at": at, "url": f"https://gh/org/a/pull/{n}"}  # noqa: E731
    fb = lambda by, at, **kw: {"by": by, "at": at, "text": "please look", **kw}  # noqa: E731

    class GH:
        def tools(self, pid):
            return [{"name": n} for n in col.GITHUB_TOOLS]

        async def call_tool(self, pid, tool, args):
            if tool == "github_my_pull_requests":
                out = {"pull_requests": [pr(5)]}
            elif tool == "github_review_feedback" and args["scope"] == "on_my_prs":
                out = {"results": [{**pr(1, "me"), "action": {"required": True, "people": ["bob", "ann"], "blocking_reviewers": ["bob"], "reasons": ["Changes requested by bob"]},
                                    "feedback": [fb("bob", "2026-10-11T09:00:00Z", state="CHANGES_REQUESTED", file="x.py", line=7)]},
                                   {**pr(2, "me"), "feedback": [fb("ann", "2026-10-10T09:00:00Z")]}]}
            elif tool == "github_review_feedback":
                out = {"results": [{**pr(3), "feedback": [fb("me", "2026-10-09T09:00:00Z")]}, {**pr(4), "feedback": [fb("me", "2026-10-09T09:00:00Z")]}]}
            else:  # others' newest comment on a pull request I reviewed
                out = {"feedback": [fb("bob", "2026-10-10T09:00:00Z" if args["number"] == 3 else "2026-10-01T09:00:00Z")]}
            return {"is_error": False, "text": "", "json": out}

    items = {i["ref"]: i for i in asyncio.run(col.collect_github(row("github-hub"), GH()))}
    assert set(items) == {"review:org/a#5", "feedback:org/a#1", "feedback:org/a#2", "reply:org/a#3"}  # #4 has no reply after my comment
    assert items["feedback:org/a#1"]["priority"] == 85 and "x.py:7" in items["feedback:org/a#1"]["detail"]
    assert items["feedback:org/a#1"]["detail"].startswith("Action required: review comments given by bob, ann, address them.")
    assert "Action required" not in items["feedback:org/a#2"]["detail"]
    assert items["feedback:org/a#2"]["priority"] == 65 and items["review:org/a#5"]["priority"] == 75
    assert items["reply:org/a#3"]["meta"]["url"] == "https://gh/org/a/pull/3" and items["reply:org/a#3"]["activity_at"] == "2026-10-10T09:00:00Z"


def test_a_github_integration_without_the_hub_tools_is_skipped():
    with pytest.raises(attention.Skip):
        asyncio.run(col.collect_github(row("github"), Mgr({"github": ["search_issues"]})))


def test_webex_meetings_is_not_scanned_like_webex_messaging():
    assert attention.collector_for(row("webex_meetings", "Webex Meetings")) is col.collect_meetings
    assert attention.collector_for(row("webex", "Webex")) is col.collect_webex
    assert attention.is_fast(row("webex_meetings", "Webex Meetings")) and not attention.is_fast(row("webex", "Webex"))  # reminders are cheap; messaging is not
    res = scan(state_with(row("webex_meetings", "Webex Meetings")))  # this server has no meetings list tool: skipped, not an error
    assert "skipped" in res["webex_meetings"] and attention.status()["ok"] is True


# ---- notifications -------------------------------------------------------------------------------------------------------
def notes():
    with SessionLocal() as db:
        return [(n.title, n.reason, n.kind) for n in db.query(Notification).order_by(Notification.id).all()]


def test_the_first_scan_of_a_source_only_learns_and_never_notifies():
    fake_source(lambda: [item("a", priority=80), item("b", priority=90)])
    scan(state_with(row("fakesrc")))
    assert notes() == []


def test_what_is_new_after_that_notifies_once():
    found = [item("a", priority=80)]
    fake_source(lambda: found)
    st = state_with(row("fakesrc"))
    scan(st)
    found.append(item("b", priority=75, meta={"url": "https://x/b"}))
    scan(st)
    assert notes() == [("title b", "new", "mention")]
    scan(st)  # nothing new: no second notification for the same item
    assert len(notes()) == 1
    with SessionLocal() as db:
        assert db.query(Notification).one().url == "https://x/b" and db.query(Notification).one().source == "fakesrc"


def test_new_activity_on_an_item_that_was_done_notifies_again_as_activity():
    state = {"sig": "s1"}
    fake_source(lambda: [item("a", priority=80, signature=state["sig"])])
    st = state_with(row("fakesrc"))
    scan(st)
    attention.set_status([attention.item_id("fakesrc", "a")], "done")
    state["sig"] = "s2"
    scan(st)
    assert notes() == [("title a", "activity", "mention")]


def test_a_seen_item_with_new_activity_notifies_but_an_unchanged_one_does_not():
    state = {"sig": "s1"}
    fake_source(lambda: [item("a", priority=80, signature=state["sig"])])
    st = state_with(row("fakesrc"))
    scan(st)
    attention.set_status([attention.item_id("fakesrc", "a")], "seen")
    scan(st)
    assert notes() == []
    state["sig"] = "s2"
    scan(st)
    assert len(notes()) == 1


def test_unimportant_items_do_not_notify(monkeypatch):
    found = []
    fake_source(lambda: found)
    st = state_with(row("fakesrc"))
    scan(st)
    found.extend([item("watch", priority=30), item("mention", priority=80)])
    scan(st)
    assert [n[0] for n in notes()] == ["title mention"]
    monkeypatch.setitem(runtime_settings._db_values, "notify_min_priority", 20)
    found.append(item("watch2", priority=30))
    scan(st)
    assert "title watch2" in [n[0] for n in notes()]


def test_a_burst_becomes_a_few_notifications_and_one_summary(monkeypatch):
    found = []
    fake_source(lambda: found)
    st = state_with(row("fakesrc"))
    scan(st)
    found.extend(item(f"i{n}", priority=60 + n) for n in range(12))
    scan(st)
    got = notes()
    assert len(got) == attention.MAX_NOTIFY + 1 and got[-1][2] == "more" and got[-1][0] == "4 more items need your attention"
    assert got[0][0] == "title i11"  # the most important first


def test_notifications_can_be_switched_off(monkeypatch):
    found = []
    fake_source(lambda: found)
    st = state_with(row("fakesrc"))
    scan(st)
    monkeypatch.setitem(runtime_settings._db_values, "notifications_enabled", False)
    found.append(item("a", priority=80))
    scan(st)
    assert notes() == [] and titles() == ["title a"]  # the item still appears on the list


def test_a_source_that_failed_before_its_first_good_scan_does_not_flood_when_it_recovers():
    state = {"fail": True}

    async def collect(r, m):
        if state["fail"]:
            raise RuntimeError("down")
        return [item(f"i{n}", priority=80) for n in range(5)]

    attention.register_collector(("fakesrc",), collect)
    attention._fast  # noqa: B018
    st = state_with(row("fakesrc"))
    asyncio.run(attention.scan(st))
    state["fail"] = False
    asyncio.run(attention.scan(st))
    assert notes() == []  # its first successful scan is the baseline


# ---- the fast collectors -------------------------------------------------------------------------------------------------
class Rec(Mgr):
    """A manager that answers by tool name from a script and records every call."""

    def __init__(self, tools, script):
        super().__init__(tools)
        self.script = script

    async def call_tool(self, pid, tool, args):
        self.calls.append((tool, args))
        out = self.script[tool]
        return {"is_error": False, "text": "", "json": out(args) if callable(out) else out}


def test_jira_asks_one_small_question_and_only_looks_closer_when_something_changed():
    tool_calls = {"full": 0}

    def search(args):
        if args["jql"].endswith("m") and "updated >= -" in args["jql"]:  # the probe
            return {"issues": probe["issues"]}
        tool_calls["full"] += 1
        return {"issues": [{"key": "ABC-1", "summary": "S", "browse_url": "u", "status": {"name": "To Do"}, "priority": {"name": "High"}, "updated": "2026-10-13T08:00:00.000+0000"}]}

    probe = {"issues": []}
    mgr = Rec({"jira": ["jira_search"]}, {"jira_search": search})
    first = asyncio.run(col.collect_jira(row("jira"), mgr))
    full_after_first = tool_calls["full"]
    assert [i["ref"] for i in first] == ["ABC-1"] and full_after_first == 4  # the four searches, once
    again = asyncio.run(col.collect_jira(row("jira"), mgr))
    assert [i["ref"] for i in again] == ["ABC-1"] and tool_calls["full"] == full_after_first  # unchanged: only the probe ran
    assert mgr.calls[-1][1]["limit"] == 1 and "currentUser()" in mgr.calls[-1][1]["jql"]
    probe["issues"] = [{"key": "ABC-1"}]
    asyncio.run(col.collect_jira(row("jira"), mgr))
    assert tool_calls["full"] == full_after_first + 4  # something changed: the full look


def test_jira_looks_in_full_again_after_fifteen_minutes_even_if_nothing_changed(monkeypatch):
    full = {"n": 0}

    def search(args):
        if "updated >= -" in args["jql"]:
            return {"issues": []}
        full["n"] += 1
        return {"issues": []}

    mgr = Rec({"jira": ["jira_search"]}, {"jira_search": search})
    asyncio.run(col.collect_jira(row("jira"), mgr))
    n = full["n"]
    later = datetime.utcnow() + timedelta(minutes=16)
    monkeypatch.setattr(col, "utcnow", lambda: later)  # due dates move with the clock
    asyncio.run(col.collect_jira(row("jira"), mgr))
    assert full["n"] == 2 * n


def test_github_asks_for_notifications_first_and_only_looks_closer_when_there_are_some():
    state = {"count": 0, "full": 0}

    def my_prs(args):
        state["full"] += 1
        return {"pull_requests": []}

    mgr = Rec({"github-hub": [*col.GITHUB_TOOLS, "github_notifications"]}, {
        "github_my_pull_requests": my_prs, "github_review_feedback": {"results": []}, "github_pull_request_feedback": {},
        "github_notifications": lambda a: {"count": state["count"], "notifications": []}})
    asyncio.run(col.collect_github(row("github-hub"), mgr))
    assert state["full"] == 1
    asyncio.run(col.collect_github(row("github-hub"), mgr))
    assert state["full"] == 1 and mgr.calls[-1][0] == "github_notifications" and mgr.calls[-1][1]["limit"] == 1
    state["count"] = 2  # GitHub has something new
    asyncio.run(col.collect_github(row("github-hub"), mgr))
    assert state["full"] == 2


def _meeting(i, title, start, host="Dana"):
    return {"id": i, "title": title, "start": start, "end": start, "webLink": f"https://webex.example/j/{i}", "hostDisplayName": host}


def _stamp(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class Meetings(Mgr):
    """Answers the reminder look (a short window) and the wide look (days) from two lists the test can change."""

    def __init__(self, rid):
        super().__init__({rid: ["webex-list-meetings"]})
        self.soon, self.later, self.rid = [], [], rid

    async def call_tool(self, pid, tool, args):
        self.calls.append((tool, args))
        wide = (datetime.fromisoformat(args["to"].replace("Z", "")) - datetime.fromisoformat(args["from"].replace("Z", ""))).days >= 1
        return {"is_error": False, "text": "", "json": {"data": {"meetings": self.later if wide else self.soon}}}


async def _meetings_scan(mgr):
    return await col.collect_meetings(row(mgr.rid, "Webex Meetings"), mgr)


@pytest.fixture
def clean_meetings():
    async def wipe():
        from app.core import cache
        await cache.delete(col.KNOWN_KEY.format(id="wm-test"))
    asyncio.run(wipe())
    yield
    asyncio.run(wipe())


def test_meetings_starting_soon_become_reminders_and_others_do_not(clean_meetings):
    from datetime import timezone
    soon = _stamp(datetime.now(timezone.utc) + timedelta(minutes=9))
    mgr = Meetings("wm-test")
    mgr.soon = [_meeting("M1", "Sprint planning", soon)]
    items = asyncio.run(_meetings_scan(mgr))
    reminders = [i for i in items if i["kind"] == "meeting"]
    assert len(reminders) == 1
    it = reminders[0]
    assert it["ref"] == "meeting:M1" and it["priority"] == 75 and it["meta"]["url"] == "https://webex.example/j/M1"
    assert it["title"].startswith("Meeting starts in ") and "Sprint planning" in it["title"] and "host Dana" in it["detail"]
    assert it["signature"] == soon  # the start time never changes: one reminder, not one per scan
    first = mgr.calls[0][1]
    assert first["includeParticipants"] is False and first["max"] == 20


def test_the_first_look_never_announces_meetings_that_were_already_scheduled(clean_meetings):
    from datetime import timezone
    day = _stamp(datetime.now(timezone.utc) + timedelta(days=2))
    mgr = Meetings("wm-test")
    mgr.later = [_meeting("A", "Planning", day), _meeting("B", "Retro", day)]
    assert [i for i in asyncio.run(_meetings_scan(mgr)) if i["kind"] == "invite"] == []  # it only learns what is there


def test_a_meeting_scheduled_after_that_is_announced_once_and_stays_a_day(clean_meetings, monkeypatch):
    from datetime import timezone
    day = _stamp(datetime.now(timezone.utc) + timedelta(days=2))
    mgr = Meetings("wm-test")

    async def go():  # one event loop, like the hub: the cache keeps its connection
        invites = lambda items: [i for i in items if i["kind"] == "invite"]  # noqa: E731
        mgr.later = [_meeting("A", "Planning", day)]
        await _meetings_scan(mgr)  # baseline
        mgr.later = [_meeting("A", "Planning", day), _meeting("N", "Design review", day, host="Ann")]
        col._last_upcoming.clear()  # ten minutes later: the wide look is due again
        first = invites(await _meetings_scan(mgr))
        calls = len(mgr.calls)
        again = invites(await _meetings_scan(mgr))  # the next scan, no wide look yet: still listed, not announced twice
        used = len(mgr.calls) - calls
        later = datetime.utcnow() + timedelta(hours=25)
        monkeypatch.setattr(col, "utcnow", lambda: later)
        col._last_upcoming.clear()
        gone = invites(await _meetings_scan(mgr))  # after a day it leaves the list
        return first, again, used, gone

    first, again, used, gone = asyncio.run(go())
    assert [i["ref"] for i in first] == ["invite:N"]
    it = first[0]
    assert it["title"] == "New meeting: Design review" and "host Ann" in it["detail"] and it["priority"] == 60 and it["meta"]["url"].endswith("/j/N")
    assert [i["ref"] for i in again] == ["invite:N"] and used == 1  # only the short reminder look ran
    assert gone == []


def test_a_new_meeting_becomes_a_notification_through_the_scan(clean_meetings):
    from datetime import timezone
    day = _stamp(datetime.now(timezone.utc) + timedelta(days=2))
    mgr = Meetings("wm-test")
    attention.register_collector(("wm-test",), col.collect_meetings, fast=True)
    st = state_with(row("wm-test", "Webex Meetings"), mgr=mgr)

    async def go():
        mgr.later = [_meeting("A", "Planning", day)]
        await attention.scan(st)
        mid = notes()
        mgr.later.append(_meeting("N", "Design review", day))
        col._last_upcoming.clear()
        await attention.scan(st)
        return mid

    mid = asyncio.run(go())
    assert mid == []
    assert [(n[0], n[2]) for n in notes()] == [("New meeting: Design review", "invite")]


def test_without_a_meetings_tool_nothing_is_scanned():
    with pytest.raises(attention.Skip):
        asyncio.run(col.collect_meetings(row("webex_meetings"), Mgr({"webex_meetings": ["other"]})))


# ---- the notification feed API -------------------------------------------------------------------------------------------
def _login(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _add(*titles_):
    with SessionLocal() as db:
        for t in titles_:
            db.add(Notification(item_id="i", source="fakesrc", kind="mention", title=t, detail="d", priority=80, url="https://x"))
        db.commit()


def test_a_client_that_just_started_gets_only_the_counters(client):
    h = _login(client)
    _add("one", "two")
    body = client.get("/api/notifications", headers=h).json()
    assert body["items"] == [] and body["latest"] >= 2 and body["unseen"] == 2 and body["last_seen"] == 0


def test_after_returns_only_newer_ones_oldest_first_and_recent_the_newest_first(client):
    h = _login(client)
    _add("one", "two", "three")
    latest = client.get("/api/notifications", headers=h).json()["latest"]
    _add("four", "five")
    news = client.get("/api/notifications", headers=h, params={"after": latest}).json()
    assert [i["title"] for i in news["items"]] == ["four", "five"] and news["latest"] == latest + 2
    assert news["items"][0]["source"] == "fakesrc" and news["items"][0]["url"] == "https://x" and news["items"][0]["seen"] is False
    recent = client.get("/api/notifications", headers=h, params={"recent": 3}).json()
    assert [i["title"] for i in recent["items"]] == ["five", "four", "three"]


def test_seen_lowers_the_badge_and_never_goes_back(client):
    h = _login(client)
    _add("a", "b", "c")
    latest = client.get("/api/notifications", headers=h).json()["latest"]
    done = client.post("/api/notifications/seen", headers=h, json={"up_to": latest - 1}).json()
    assert done["unseen"] == 1 and done["last_seen"] == latest - 1
    assert client.post("/api/notifications/seen", headers=h, json={"up_to": 1}).json()["last_seen"] == latest - 1  # never back
    assert client.post("/api/notifications/seen", headers=h, json={}).json()["unseen"] == 0
    assert client.post("/api/notifications/seen", headers=h, json={"up_to": 10 ** 9}).json()["last_seen"] == latest  # not past the end
    marked = client.get("/api/notifications", headers=h, params={"recent": 1}).json()["items"][0]
    assert marked["seen"] is True


def test_the_feed_is_for_admins_only(client):
    assert client.get("/api/notifications").status_code == 401
    assert client.post("/api/notifications/seen", json={}).status_code == 401


def test_source_names_are_shown_in_words(client):
    h = _login(client)
    with SessionLocal() as db:
        from app.core.models import Plugin
        db.add(Plugin(id="nt-gh", name="GitHub (my repositories and pull requests)", icon="x", enabled=False, source="custom", config={"transport": "streamable_http", "url": "https://x"}, secret_names=[]))
        db.add(Notification(item_id="i", source="nt-gh", kind="review", title="t", detail="d", priority=75, url=""))
        db.commit()
    try:
        item_ = client.get("/api/notifications", headers=h, params={"recent": 1}).json()["items"][0]
        assert item_["source_name"] == "GitHub"
    finally:
        with SessionLocal() as db:
            from app.core.models import Plugin
            db.query(Plugin).filter(Plugin.id == "nt-gh").delete()
            db.commit()
