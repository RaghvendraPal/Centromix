"""Configured Atlassian sites reach chat tool calls without resource discovery or model disclosure."""
import asyncio
import copy
from types import SimpleNamespace

import pytest

from app.core import agent


SITE = "https://example.atlassian.net"


def connection(pid="atlassian", site=SITE, url="https://mcp.atlassian.com/v2/mcp"):
    return SimpleNamespace(id=pid, name="Jira (OAuth)", enabled=True, adapter=None,
                           config={"url": url, "jira_cloud_id": site}, tool_overrides={})


class Manager:
    def __init__(self):
        self.calls = []
        self.schema = {"type": "object", "properties": {
            "cloudId": {"type": "string", "description": "Atlassian site"},
            "issueIdOrKey": {"type": "string"},
        }, "required": ["cloudId", "issueIdOrKey"]}

    def is_ready(self, pid):
        return True

    def tools(self, pid):
        return [{"name": "getJiraIssue", "description": "Read an issue", "input_schema": self.schema,
                 "read_only": True, "destructive": False}]

    async def call_tool(self, pid, name, args):
        self.calls.append((pid, name, args))
        return {"text": '{"summary":"Example"}', "is_error": False}


@pytest.fixture(autouse=True)
def no_external_state(monkeypatch):
    monkeypatch.setattr(agent, "rt", SimpleNamespace(agent_routing=False))
    monkeypatch.setattr(agent.attention, "virtual_row", lambda: SimpleNamespace(enabled=False))
    monkeypatch.setattr(agent.agents, "available", lambda mgr, reg, counts: [{"id": r.id} for r in reg.list_all()])


def run_chat(monkeypatch, rows, mgr, args, approve=None):
    reg = SimpleNamespace(list_all=lambda: rows)
    calls = []

    async def step(messages, tools, system, max_tokens, **kw):
        calls.append(tools)
        if len(calls) == 1:
            return [{"type": "tool_use", "id": "t1", "name": f"{rows[0].id}__getJiraIssue", "input": args}]
        return [{"type": "text", "text": "Example summary"}]

    monkeypatch.setattr(agent.llm, "step", step)
    result = asyncio.run(agent.chat([{"role": "user", "content": "Summarize ABC-1"}], mgr, reg, approve=approve))
    return result, calls[0]


def test_configured_site_is_optional_to_model_and_injected_locally(monkeypatch):
    mgr = Manager()
    original = copy.deepcopy(mgr.schema)
    args = {"issueIdOrKey": "ABC-1"}
    result, tools = run_chat(monkeypatch, [connection(site=SITE + "/")], mgr, args)
    assert mgr.calls == [("atlassian", "getJiraIssue", {**args, "cloudId": SITE})]
    assert "cloudId" not in tools[0]["input_schema"]["required"]
    assert tools[0]["input_schema"]["required"] == ["issueIdOrKey"]
    assert "configured site" in tools[0]["description"]
    assert SITE not in str(tools)
    assert mgr.schema == original and args == {"issueIdOrKey": "ABC-1"}
    assert result["status"] == "done"


def test_explicit_site_is_preserved(monkeypatch):
    mgr = Manager()
    args = {"issueIdOrKey": "ABC-1", "cloudId": "another-cloud-id"}
    run_chat(monkeypatch, [connection()], mgr, args)
    assert mgr.calls[0][2] == args


@pytest.mark.parametrize("site,url", [
    ("", "https://mcp.atlassian.com/v2/mcp"),
    (SITE, "https://other.example/mcp"),
    (SITE, "https://mcp.atlassian.com.other.example/mcp"),
])
def test_unconfigured_or_other_servers_keep_original_schema_and_arguments(monkeypatch, site, url):
    mgr = Manager()
    args = {"issueIdOrKey": "ABC-1"}
    _, tools = run_chat(monkeypatch, [connection(site=site, url=url)], mgr, args)
    assert tools[0]["input_schema"] == mgr.schema
    assert mgr.calls[0][2] == args


def test_sites_are_scoped_to_the_called_integration(monkeypatch):
    mgr = Manager()
    rows = [connection(pid="work", site="work-cloud-id"), connection(pid="personal", site="personal-cloud-id")]
    run_chat(monkeypatch, rows, mgr, {"issueIdOrKey": "ABC-1"})
    assert mgr.calls[0][2]["cloudId"] == "work-cloud-id"


def test_tools_without_cloud_id_are_not_modified():
    mgr = Manager()
    mgr.schema = {"type": "object", "properties": {}, "required": []}
    reg = SimpleNamespace(list_all=lambda: [connection()])
    tools, _ = agent.build_tools(mgr, reg)
    assert tools[0]["input_schema"] == mgr.schema
    assert "configured site" not in tools[0]["description"]


@pytest.mark.parametrize("approve,status,expected_calls", [
    (None, "needs_confirmation", 0),
    (False, "done", 0),
    (True, "done", 1),
])
def test_configured_site_preserves_tool_confirmation(monkeypatch, approve, status, expected_calls):
    mgr = Manager()
    row = connection()
    row.tool_overrides = {"getJiraIssue": {"confirm": True}}
    result, _ = run_chat(monkeypatch, [row], mgr, {"issueIdOrKey": "ABC-1"}, approve=approve)
    assert result["status"] == status and len(mgr.calls) == expected_calls
    if mgr.calls:
        assert mgr.calls[0][2]["cloudId"] == SITE
