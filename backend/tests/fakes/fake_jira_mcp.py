"""A tiny fake mcp-atlassian server (stdio) for the Jira page tests. Search returns every issue and echoes what it was asked."""
import json

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("fake-jira")
P = lambda n, e: {"account_id": f"acc-{n}", "display_name": n, "name": n, "email": e}  # noqa: E731
ISSUES = {
    "ABC-1": {"id": "1", "key": "ABC-1", "summary": "Fix login redirect", "browse_url": "https://jira.example/browse/ABC-1",
              "description": "Users bounce back to the login page.\n\nh3. Acceptance Criteria\n* Login redirects to the dashboard\n* No loop on expired sessions\n\nh3. Notes\nSee the incident.",
              "status": {"name": "In Progress", "category": "In Progress"}, "issue_type": {"name": "Bug"}, "priority": {"name": "High"},
              "assignee": P("Alex", "alex@x.com"), "reporter": P("Bo", "bo@x.com"), "labels": ["auth", "p1"], "duedate": "2026-10-12",
              "updated": "2026-10-10T10:00:00.000+0000", "created": "2026-10-01T08:00:00.000+0000", "customfield_10070": {"value": "Phoenix"},
              "comments": [{"id": "c1", "body": "Looking into it", "author": P("Bo", "bo@x.com"), "created": "2026-10-09T09:00:00.000+0000"},
                           {"id": "c2", "body": "Found the cause", "author": P("Alex", "alex@x.com"), "created": "2026-10-10T09:00:00.000+0000"}]},
    "ABC-2": {"id": "2", "key": "ABC-2", "summary": "Add audit log", "browse_url": "https://jira.example/browse/ABC-2", "description": "Record admin actions.",
              "status": {"name": "To Do", "category": "To Do"}, "issue_type": {"name": "Story"}, "priority": {"name": "Medium"},
              "assignee": P("Alex", "alex@x.com"), "reporter": P("Cy", "cy@x.com"), "labels": [], "updated": "2026-10-08T10:00:00.000+0000",
              "created": "2026-10-02T08:00:00.000+0000", "customfield_10073": {"value": "- every admin action is recorded"}, "comments": []},
}


@mcp.tool()
def jira_search(jql: str, fields: str = "", limit: int = 10, page_token: str = "") -> str:
    items = [{k: v for k, v in i.items()} for i in ISSUES.values()][:limit]
    return json.dumps({"total": 2, "issues": items, "next_page_token": "" if page_token else "tok-2",
                       "echo": {"jql": jql, "fields": fields, "limit": limit, "page_token": page_token}})


@mcp.tool()
def jira_search_fields(keyword: str, limit: int = 10) -> str:
    k = keyword.lower()
    if "acceptance" in k:
        return json.dumps([{"id": "customfield_10116", "name": "z_Acceptance Criteria", "custom": True},
                           {"id": "customfield_10073", "name": "Acceptance Criteria", "custom": True}])
    if "team" in k:
        return json.dumps([{"id": "customfield_10001", "name": "Team", "custom": True}, {"id": "customfield_10070", "name": "Scrum Team", "custom": True},
                           {"id": "issuelinks", "name": "Linked work items", "custom": False}])
    return "[]"


@mcp.tool()
def jira_get_issue(issue_key: str, fields: str = "", comment_limit: int = 10) -> str:
    return json.dumps(ISSUES[issue_key])


@mcp.tool()
def jira_add_comment(issue_key: str, body: str) -> str:
    ISSUES[issue_key]["comments"].append({"id": f"c{len(ISSUES[issue_key]['comments']) + 5}", "body": body, "author": P("Alex", "alex@x.com"),
                                          "created": "2026-10-11T08:00:00.000+0000"})
    return json.dumps({"success": True})


@mcp.tool()
def jira_get_user_profile(user_identifier: str) -> str:
    if user_identifier == "dana@x.com":
        return json.dumps({"success": True, "user": P("Dana", "dana@x.com")})
    raise ValueError("user not found")


if __name__ == "__main__":
    mcp.run()
