"""Bundled GitHub MCP server (stdio). Started by the hub with `python -m app.hub_mcp.github`.

Environment: GITHUB_TOKEN (personal access token, required), GITHUB_API_URL (default https://api.github.com; for GitHub Enterprise
Server use https://<host>/api/v3). Every tool only reads."""
import os
import sys

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from .github_api import GitHub

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
mcp = FastMCP("github-hub")
_gh: GitHub | None = None


def gh() -> GitHub:
    global _gh
    if _gh is None:
        token = os.environ.get("GITHUB_TOKEN", "")
        if not token:
            raise RuntimeError("GITHUB_TOKEN is not set")
        _gh = GitHub(httpx.AsyncClient(
            base_url=os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/"), timeout=30,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}))
    return _gh


@mcp.tool(annotations=READ)
async def github_whoami() -> dict:
    """The GitHub user the token belongs to."""
    return await gh().whoami()


@mcp.tool(annotations=READ)
async def github_my_repositories(limit: int = 300, include_archived: bool = False) -> dict:
    """List every repository I am part of (owner, collaborator or through an organisation), most recently pushed first, with my role."""
    return await gh().repositories(limit, include_archived)


@mcp.tool(annotations=READ)
async def github_my_pull_requests(relation: str = "contributed", state: str = "open", limit: int = 30) -> dict:
    """List pull requests by how I relate to them. relation: contributed (default: I opened, reviewed or commented on it), authored,
    reviewed, commented, review_requested, assigned, involved. state: open (default), closed, merged, all. Newest activity first."""
    return await gh().pull_requests(relation, state, limit)


@mcp.tool(annotations=READ)
async def github_pull_request_feedback(repo: str, number: int, only_by: str = "", exclude_by: str = "", max_items: int = 40) -> dict:
    """Reviews, inline review comments and conversation comments of one pull request (repo is owner/name), newest first.
    only_by / exclude_by take a GitHub login or "me"."""
    return await gh().pr_feedback(repo, number, only_by or None, exclude_by or None, max_items)


@mcp.tool(annotations=READ)
async def github_review_feedback(scope: str = "on_my_prs", state: str = "open", max_prs: int = 10, days: int = 30) -> dict:
    """Review comments across pull requests. scope on_my_prs: feedback others left on pull requests I opened. scope by_me: review
    comments I left on pull requests opened by somebody else. Only comments from the last `days` days; newest first."""
    return await gh().review_feedback(scope, state, max_prs, days)


@mcp.tool(annotations=READ)
async def github_pull_request_conversation(repo: str, number: int) -> dict:
    """The conversation of one pull request (repo is owner/name) like GitHub's conversation tab: description, comments, reviews and review
    threads with every reply, whether each thread is resolved or outdated, and which threads need my reply. Chronological."""
    return await gh().conversation(repo, number)


@mcp.tool(annotations=READ)
async def github_notifications(since: str = "", limit: int = 30) -> dict:
    """What GitHub says needs me: review requests, mentions, replies and assignments (participating only), newest first. `since` is an ISO
    time; with it only newer ones come back. A cheap way to learn that something changed."""
    return await gh().notifications(since, limit)


WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True)


@mcp.tool(annotations=WRITE)
async def github_reply_to_review_thread(thread_id: str, body: str) -> dict:
    """WRITE: reply in a review thread of a pull request (thread_id comes from github_pull_request_conversation). Posted as me."""
    return await gh().reply_to_thread(thread_id, body)


@mcp.tool(annotations=WRITE)
async def github_set_review_thread_resolved(thread_id: str, resolved: bool = True) -> dict:
    """WRITE: mark a review thread resolved (resolved=true) or reopen it (resolved=false)."""
    return await gh().set_thread_resolved(thread_id, resolved)


@mcp.tool(annotations=WRITE)
async def github_comment_on_pull_request(repo: str, number: int, body: str) -> dict:
    """WRITE: add a comment to the conversation of a pull request (repo is owner/name). Posted as me."""
    return await gh().comment_on_pr(repo, number, body)


if __name__ == "__main__":
    if not os.environ.get("GITHUB_TOKEN"):
        sys.exit("GITHUB_TOKEN is not set")
    mcp.run()
