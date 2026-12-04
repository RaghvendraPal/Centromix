import asyncio
from types import SimpleNamespace

import pytest

from app.core import attention_collectors as collectors


class JiraManager:
    def __init__(self):
        self.calls = []

    def tools(self, plugin_id):
        return [{"name": "searchJiraIssuesUsingJql"}]

    async def call_tool(self, plugin_id, tool, args):
        self.calls.append(args)
        if args["maxResults"] == 1:
            return {"is_error": False, "json": {"issues": []}}
        return {"is_error": False, "json": {"issues": [
            {"key": "TEST-1", "fields": {"summary": "Example", "status": {"name": "Open"}}}
        ]}}


def test_rovo_uses_selected_site_for_full_scan_probe_and_site_changes():
    collectors.reset_caches()
    mgr = JiraManager()
    row = SimpleNamespace(id="rovo-test", config={"jira_cloud_id": "https://one.atlassian.net"})
    assert asyncio.run(collectors.collect_jira(row, mgr))[0]["ref"] == "TEST-1"
    assert len(mgr.calls) == 4
    assert all(call["cloudId"] == row.config["jira_cloud_id"] for call in mgr.calls)
    asyncio.run(collectors.collect_jira(row, mgr))
    assert len(mgr.calls) == 5 and mgr.calls[-1]["cloudId"] == row.config["jira_cloud_id"]
    row.config["jira_cloud_id"] = "https://two.atlassian.net"
    asyncio.run(collectors.collect_jira(row, mgr))
    assert len(mgr.calls) == 9
    assert all(call["cloudId"] == row.config["jira_cloud_id"] for call in mgr.calls[-4:])
    collectors.reset_caches()


def test_rovo_without_site_reports_how_to_configure_it():
    mgr = JiraManager()
    with pytest.raises(RuntimeError, match="Jira site URL or cloud ID"):
        asyncio.run(collectors.collect_jira(SimpleNamespace(id="rovo-test", config={}), mgr))
    assert not mgr.calls
