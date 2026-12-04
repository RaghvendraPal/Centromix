"""Intent routing, specialist agents and skills, with a scripted model and fake integrations (no network)."""
import asyncio
from types import SimpleNamespace

import pytest

from app.core import agent, llm, runtime_settings, skills

PW = "correct-horse-battery"


def row(pid, name, adapter=None):
    return SimpleNamespace(id=pid, name=name, enabled=True, adapter=adapter, config={}, tool_overrides={})


def tool(name, ro=True):
    return {"name": name, "description": name, "input_schema": {"type": "object", "properties": {}}, "read_only": ro, "destructive": not ro}


class Reg:
    def __init__(self, rows):
        self.rows = rows

    def list_all(self):
        return self.rows


class Mgr:
    def __init__(self, tools):
        self._tools = tools

    def is_ready(self, pid):
        return pid in self._tools

    def tools(self, pid):
        return self._tools[pid]


REG = Reg([row("jira", "Jira", "jira"), row("webex", "Webex")])  # no adapter: the hub-side Webex tools are tested separately
MGR = Mgr({"jira": [tool("jira_search"), tool("jira_transition_issue", ro=False)], "webex": [tool("webex-search-spaces")]})


class ScriptedModel:
    """Answers the router from `router_reply`, and records what the answering call was given."""

    def __init__(self, router_reply):
        self.router_reply, self.router_system, self.answer_tools, self.answer_system, self.calls = router_reply, None, None, None, 0

    async def step(self, messages, tools, system, max_tokens=2000, **kw):
        self.calls += 1
        if not tools and "route a user's request" in system:
            self.router_system = system
            if isinstance(self.router_reply, Exception):
                raise self.router_reply
            return [{"type": "text", "text": self.router_reply}]
        self.answer_tools, self.answer_system = [t["name"] for t in tools], system
        return [{"type": "text", "text": "ok"}]


@pytest.fixture(autouse=True)
def no_attention_agent(monkeypatch):
    """The always-on attention agent is tested in test_the_attention_agent.py; here only Jira and Webex take part."""
    monkeypatch.setitem(runtime_settings._db_values, "attention_enabled", False)


@pytest.fixture
def model(monkeypatch):
    def make(reply):
        m = ScriptedModel(reply)
        monkeypatch.setattr(llm, "step", m.step)
        return m
    return make


def ask(text="hi", **kw):
    return asyncio.run(agent.chat([{"role": "user", "content": text}], MGR, REG, **kw))


def test_one_agent_gets_only_its_tools_and_its_instructions(model):
    m = model('{"agents": ["jira"], "skills": ["jira-close"], "reason": "closing issues"}')
    r = ask("close ABC-1")
    assert m.answer_tools == ["jira__jira_search", "jira__jira_transition_issue"]  # no Webex tools
    assert "Jira specialist" in m.answer_system and "Webex specialist" not in m.answer_system
    assert "Skill: Jira: close issues" in m.answer_system and "Skill: Jira: create from" not in m.answer_system  # only the matching playbook
    assert r["route"]["agents"] == ["jira"] and r["route"]["labels"] == ["Jira agent"] and r["route"]["mode"] == "routed"
    assert r["route"]["skills"] == ["jira-close"] and r["route"]["skill_labels"] == ["Jira: close issues"]


def test_several_agents_and_a_cross_tool_skill(model):
    skills.upsert("cross-demo", {"title": "Cross demo", "description": "A request that spans every tool", "instructions": "Use every agent.",
                                 "applies_to": ["*"]})
    try:
        m = model('{"agents": ["jira", "webex"], "skills": ["cross-demo"], "reason": "spans tools"}')
        ask("do something across tools")
        assert sorted(m.answer_tools) == ["jira__jira_search", "jira__jira_transition_issue", "webex__webex-search-spaces"]
        assert "Skill: Cross demo\nUse every agent." in m.answer_system
    finally:
        skills.delete("cross-demo")


def test_no_agent_means_no_tools(model):
    m = model('{"agents": [], "skills": [], "reason": "just a greeting"}')
    r = ask("hello")
    assert m.answer_tools == [] and "specialist" not in m.answer_system
    assert r["route"]["agents"] == [] and r["status"] == "done"


def test_unknown_ids_from_the_model_are_dropped(model):
    m = model('Sure! {"agents": ["jira", "rm-rf"], "skills": ["nope", "jira-comment"], "reason": "x"}')
    r = ask("comment on ABC-1")
    assert r["route"]["agents"] == ["jira"] and r["route"]["skills"] == ["jira-comment"]
    assert m.answer_tools[0].startswith("jira__")


def test_a_chosen_skill_brings_its_agent_even_if_the_router_forgot_it(model):
    model('{"agents": [], "skills": ["webex-unread"], "reason": "x"}')
    assert ask("unread?")["route"]["agents"] == ["webex"]


@pytest.mark.parametrize("reply", ["not json at all", '{"agents": "jira"}', RuntimeError("model down")])
def test_a_router_that_fails_falls_back_to_every_tool(model, reply):
    m = model(reply)
    r = ask("anything")
    assert r["route"]["mode"] == "fallback" and r["route"]["skills"] == []
    assert len(m.answer_tools) == 3 and r["status"] == "done"  # still answers, with all tools


def test_routing_can_be_switched_off(model, monkeypatch):
    m = model('{"agents": ["jira"], "skills": [], "reason": ""}')
    monkeypatch.setitem(runtime_settings._db_values, "agent_routing", False)
    r = ask("close ABC-1")
    assert m.router_system is None and r["route"] is None  # no routing call at all
    assert len(m.answer_tools) == 3 and "Jira specialist" not in m.answer_system


def test_an_approval_continues_with_the_same_agents_and_skills(model):
    m = model('{"agents": ["webex"], "skills": [], "reason": "should not be asked"}')
    history = [{"role": "user", "content": "close ABC-1"},
               {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "jira__jira_transition_issue", "input": {}}]}]
    asyncio.run(agent.chat(history, MGR, REG, approve=False, provider=None, prior_skills=["jira-close"]))
    assert m.router_system is None  # no new routing on an approval
    assert m.answer_tools == ["jira__jira_search", "jira__jira_transition_issue"] and "Skill: Jira: close issues" in m.answer_system


def test_disabled_skills_are_not_offered_to_the_router(model):
    skills.upsert("jira-close", {"title": "Jira: close issues", "description": "Close issues for the user", "instructions": "x" * 20,
                                 "applies_to": ["jira"], "enabled": False})
    try:
        m = model('{"agents": ["jira"], "skills": [], "reason": ""}')
        ask("hi")
        assert "- jira-close:" not in m.router_system and "- jira-comment:" in m.router_system
    finally:
        skills.delete("jira-close")


def test_a_custom_skill_is_offered_and_its_text_reaches_the_model(model):
    skills.upsert("weekly-status", {"title": "Weekly status", "description": "Write my weekly status update",
                                    "instructions": "List five bullets from closed Jira issues.", "applies_to": ["*"]})
    try:
        m = model('{"agents": ["jira"], "skills": ["weekly-status"], "reason": "x"}')
        ask("weekly status please")
        assert "- weekly-status: Write my weekly status update" in m.router_system
        assert "Skill: Weekly status\nList five bullets from closed Jira issues." in m.answer_system
    finally:
        skills.delete("weekly-status")


def test_skills_whose_integration_is_not_connected_are_not_offered(model):
    only_jira = Mgr({"jira": MGR._tools["jira"]})
    m = model('{"agents": ["jira"], "skills": [], "reason": ""}')
    asyncio.run(agent.chat([{"role": "user", "content": "hi"}], only_jira, REG))
    assert m.router_system is None or "webex-unread" not in m.router_system  # single agent: no router call needed or no webex skills


# ---- skills API --------------------------------------------------------------------------------------------------------
def login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": email, "password": PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_skills_api_lists_overrides_resets_and_creates(client):
    admin = login(client, "admin@example.com")
    ids = {s["id"]: s for s in client.get("/api/skills", headers=admin).json()}
    assert {"jira-close", "jira-test-plan", "webex-unread", "attention-digest"} <= set(ids) and ids["jira-close"]["builtin"]
    body = {"title": "Jira: close issues", "description": "Close issues the way my team does", "instructions": "Always add a comment.",
            "applies_to": ["jira"], "enabled": True}
    after = {s["id"]: s for s in client.put("/api/skills/jira-close", headers=admin, json=body).json()}
    assert after["jira-close"]["overridden"] and after["jira-close"]["instructions"] == "Always add a comment."
    reset = {s["id"]: s for s in client.delete("/api/skills/jira-close", headers=admin).json()}
    assert not reset["jira-close"]["overridden"] and "transitions" in reset["jira-close"]["instructions"]
    made = {s["id"]: s for s in client.put("/api/skills/my-skill", headers=admin, json={**body, "title": "Mine"}).json()}
    assert made["my-skill"]["builtin"] is False
    assert "my-skill" not in {s["id"] for s in client.delete("/api/skills/my-skill", headers=admin).json()}
    assert client.put("/api/skills/Bad Id!", headers=admin, json=body).status_code == 422
    assert client.put("/api/skills/ok-id", headers=admin, json={**body, "instructions": "short"}).status_code == 422


def test_only_admins_manage_skills(client):
    admin = login(client, "admin@example.com")
    client.post("/api/users", headers=admin, json={"email": "skillbob@example.com", "password": PW})
    bob = login(client, "skillbob@example.com")
    assert client.get("/api/skills", headers=bob).status_code == 403
    assert client.get("/api/skills").status_code == 401
