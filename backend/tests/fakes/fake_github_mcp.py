"""A tiny fake of the hub's bundled GitHub server (stdio) for the GitHub page tests. Echoes the arguments it was given."""
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("fake-github")
PR = {"repo": "org/a", "number": 7, "title": "Add retry", "author": "me", "state": "open", "draft": False, "updated_at": "2026-10-11T08:00:00Z",
      "created_at": "2026-10-01T08:00:00Z", "conversation_comments": 2, "url": "https://gh.example/org/a/pull/7", "my_role": ["authored"]}


@mcp.tool()
def github_my_repositories(limit: int = 300, include_archived: bool = False) -> dict:
    return {"login": "me", "count": 1, "truncated": False, "repositories": [
        {"name": "org/a", "private": True, "role": "write", "fork": False, "archived": include_archived, "pushed_at": "2026-10-10T08:00:00Z",
         "url": "https://gh.example/org/a", "description": f"limit={limit}"}]}


@mcp.tool()
def github_my_pull_requests(relation: str = "contributed", state: str = "open", limit: int = 30) -> dict:
    return {"login": "me", "relation": relation, "state": state, "count": 1, "pull_requests": [{**PR, "title": f"{PR['title']} ({relation}/{state}/{limit})"}]}


@mcp.tool()
def github_review_feedback(scope: str = "on_my_prs", state: str = "open", max_prs: int = 10, days: int = 30) -> dict:
    fb = {"kind": "inline", "by": "bob", "at": "2026-10-11T09:00:00Z", "file": "x.py", "line": 7, "reply": False, "text": f"{scope}/{days}", "url": "https://gh.example/c"}
    return {"login": "me", "scope": scope, "state": state, "days": days, "pull_requests_checked": 1, "pull_requests_with_feedback": 1, "could_not_read": 0,
            "results": [{"repo": "org/a", "number": 7, "title": "Add retry", "author": "me", "state": "open", "url": PR["url"],
                         "counts": {"reviews": 0, "inline": 1, "comments": 0}, "feedback": [fb]}], "note": "n"}


@mcp.tool()
def github_pull_request_feedback(repo: str, number: int) -> dict:
    return {}


@mcp.tool()
def github_pull_request_conversation(repo: str, number: int) -> dict:
    return {"viewer": "me", "pr": {"repo": repo, "number": number, "id": "PR1", "title": "Add retry", "state": "open", "author": "me", "url": PR["url"]},
            "counts": {"threads": 1, "unresolved": 1, "needs_reply": 1},
            "timeline": [{"kind": "thread", "id": "T1", "path": "x.py", "line": 7, "resolved": False, "needs_reply": True, "diff": "+new",
                          "comments": [{"id": "K1", "by": "bob", "at": "2026-10-03T08:02:00Z", "text": "rename this", "url": "k"}], "at": "2026-10-03T08:02:00Z"}]}


@mcp.tool()
def github_reply_to_review_thread(thread_id: str, body: str) -> dict:
    return {"ok": True, "url": f"reply:{thread_id}:{body}"}


@mcp.tool()
def github_set_review_thread_resolved(thread_id: str, resolved: bool = True) -> dict:
    return {"ok": True, "resolved": resolved, "url": thread_id}


@mcp.tool()
def github_comment_on_pull_request(repo: str, number: int, body: str) -> dict:
    return {"ok": True, "url": f"comment:{repo}#{number}:{body}"}


@mcp.tool()
def github_whoami() -> dict:
    return {"login": "me"}


if __name__ == "__main__":
    mcp.run()
