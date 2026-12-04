"""Searching and reading never needs approval; changing something always does, and says what it is about to do."""
import asyncio
from types import SimpleNamespace

import pytest

from app.core import agent, llm, runtime_settings, tool_policy as tp


@pytest.mark.parametrize("name", ["jira_search", "jira_get_issue", "webex-search-spaces", "webex-get-message", "searchJiraIssuesUsingJql",
                                  "getJiraIssue", "getConfluencePageDescendants", "list_projects", "lookupJiraAccountId", "atlassianUserInfo",
                                  "getVisibleJiraProjects", "hub_webex_read_space", "fetch", "search",
                                  "git_status", "git_log", "git_branch", "git_diff", "git_diff_staged", "git_show"])
def test_names_that_only_read_are_read_only_without_a_hint(name):
    assert tp.is_read_only(name, None) is True


@pytest.mark.parametrize("name", ["jira_create_issue", "jira_add_comment", "webex-create-message", "createJiraIssue", "transitionJiraIssue",
                                  "editJiraIssue", "jira_delete_issue", "webex-update-space", "jira_batch_create_issues", "addWorklogToJiraIssue",
                                  "updateConfluencePage", "webex-share-file", "jira_link_to_epic", "do_something_odd", "run_query", "mark_read_and_send",
                                  "git_add", "git_commit", "git_reset", "git_checkout", "git_create_branch"])
def test_writes_and_unclear_names_need_approval_without_a_hint(name):
    assert tp.is_read_only(name, None) is False


def test_the_servers_own_hint_wins_over_the_name():
    assert tp.is_read_only("jira_create_issue", True) is True  # the server says it only reads
    assert tp.is_read_only("jira_search", False) is False  # the server says it changes something
    assert tp.is_read_only("jira_search", True, destructive_hint=True) is False  # destructive is never read-only


def test_destructive_actions_are_recognised():
    assert tp.is_destructive("jira_delete_issue", None) and tp.is_destructive("webex-remove-member", None) and tp.is_destructive("x", True)
    assert not tp.is_destructive("jira_add_comment", None)


@pytest.mark.parametrize("tool,plugin,want", [("jira_transition_issue", "jira", "Move issue"), ("jira_add_comment", "jira", "Add comment"),
                                              ("webex-create-thread-reply", "webex", "Create thread reply"), ("jira_delete_issue", "x", "Delete issue"),
                                              ("editJiraIssue", "jira", "Edit issue"), ("jira_link_to_epic", "jira", "Link to epic")])
def test_a_change_is_described_in_plain_words(tool, plugin, want):
    assert tp.describe(tool, plugin) == want


# ---- through the chat loop ---------------------------------------------------------------------------------------------
def row(pid):
    return SimpleNamespace(id=pid, name=pid.title(), enabled=True, adapter=None, config={}, tool_overrides={})


class Mgr:
    def __init__(self):
        self.called = []
        self._tools = {"jira": [
            {"name": "searchJiraIssuesUsingJql", "description": "", "input_schema": {}, "read_only": tp.is_read_only("searchJiraIssuesUsingJql", None), "destructive": False},
            {"name": "transitionJiraIssue", "description": "", "input_schema": {}, "read_only": tp.is_read_only("transitionJiraIssue", None), "destructive": False},
            {"name": "deleteJiraIssue", "description": "", "input_schema": {}, "read_only": False, "destructive": True}]}

    def is_ready(self, pid):
        return True

    def tools(self, pid):
        return self._tools[pid]

    async def call_tool(self, pid, tool, args):
        self.called.append(tool)
        return {"is_error": False, "text": "ok", "json": None}


def run_chat(monkeypatch, calls):
    """A model that asks for these tool calls one after the other, then answers."""
    monkeypatch.setitem(runtime_settings._db_values, "attention_enabled", False)
    monkeypatch.setitem(runtime_settings._db_values, "agent_routing", False)
    queue = list(calls)

    async def step(messages, tools, system, max_tokens=2000, **kw):
        if queue:
            return [{"type": "tool_use", "id": f"c{len(queue)}", "name": queue.pop(0), "input": {"issue_key": "ABC-1"}}]
        return [{"type": "text", "text": "done"}]

    monkeypatch.setattr(llm, "step", step)
    mgr = Mgr()
    reg = SimpleNamespace(list_all=lambda: [row("jira")])
    res = asyncio.run(agent.chat([{"role": "user", "content": "go"}], mgr, reg))
    return res, mgr


def test_a_search_runs_straight_away_with_no_approval(monkeypatch):
    res, mgr = run_chat(monkeypatch, ["jira__searchJiraIssuesUsingJql"])
    assert res["status"] == "done" and mgr.called == ["searchJiraIssuesUsingJql"]


def test_a_change_pauses_and_says_what_it_is_about_to_do(monkeypatch):
    res, mgr = run_chat(monkeypatch, ["jira__transitionJiraIssue"])
    assert res["status"] == "needs_confirmation" and mgr.called == []  # nothing ran
    p = res["pending"][0]
    assert (p["title"], p["plugin"], p["tool"], p["args"], p["destructive"]) == ("Move issue", "jira", "transitionJiraIssue", {"issue_key": "ABC-1"}, False)


def test_a_delete_is_flagged_as_destructive(monkeypatch):
    res, _ = run_chat(monkeypatch, ["jira__deleteJiraIssue"])
    assert res["pending"][0]["destructive"] is True and res["pending"][0]["title"] == "Delete issue"


def test_a_search_followed_by_a_change_runs_the_search_then_pauses_only_for_the_change(monkeypatch):
    res, mgr = run_chat(monkeypatch, ["jira__searchJiraIssuesUsingJql", "jira__transitionJiraIssue"])
    assert mgr.called == ["searchJiraIssuesUsingJql"] and res["status"] == "needs_confirmation"
    assert [p["tool"] for p in res["pending"]] == ["transitionJiraIssue"]
