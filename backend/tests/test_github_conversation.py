"""One pull request as a conversation (GraphQL): threads with replies, resolved state, what needs my reply, and the three write actions."""
import json

import httpx
import pytest

from app.core import tool_policy as tp
from app.hub_mcp.github_api import GitHub, GitHubError, graphql_url

PR = {"id": "PR_1", "number": 7, "title": "Add retry", "body": "Adds a retry.\n\nCloses #3", "url": "https://gh/org/a/pull/7", "state": "OPEN", "isDraft": False, "merged": False,
      "createdAt": "2026-10-01T08:00:00Z", "updatedAt": "2026-10-11T09:00:00Z", "baseRefName": "main", "headRefName": "feature/retry", "additions": 40, "deletions": 5,
      "changedFiles": 3, "reviewDecision": "CHANGES_REQUESTED", "author": {"login": "me"}, "labels": {"nodes": [{"name": "backend", "color": "00ff00"}]},
      "reviewRequests": {"nodes": [{"requestedReviewer": {"login": "cy"}}, {"requestedReviewer": {"name": "core-team"}}]},
      "comments": {"nodes": [{"id": "C1", "body": "Please add tests", "createdAt": "2026-10-02T08:00:00Z", "url": "u1", "author": {"login": "bob"}}]},
      "reviews": {"nodes": [{"id": "R1", "state": "CHANGES_REQUESTED", "body": "Needs work", "createdAt": "2026-10-03T08:00:00Z", "url": "u2", "author": {"login": "bob"}},
                            {"id": "R2", "state": "COMMENTED", "body": "", "createdAt": "2026-10-03T08:01:00Z", "url": "u3", "author": {"login": "bob"}}]},
      "reviewThreads": {"nodes": [
          {"id": "T1", "isResolved": False, "isOutdated": False, "path": "x.py", "line": 7, "originalLine": 7, "startLine": None, "diffSide": "RIGHT", "resolvedBy": None,
           "comments": {"nodes": [{"id": "K1", "body": "rename this", "createdAt": "2026-10-03T08:02:00Z", "url": "k1", "diffHunk": "@@ -1,3 +1,3 @@\n a\n-b\n+c", "author": {"login": "bob"}}]}},
          {"id": "T2", "isResolved": False, "isOutdated": True, "path": "y.py", "line": None, "originalLine": 2, "resolvedBy": None,
           "comments": {"nodes": [{"id": "K2", "body": "why?", "createdAt": "2026-10-03T09:00:00Z", "url": "k2", "diffHunk": "", "author": {"login": "bob"}},
                                  {"id": "K3", "body": "because", "createdAt": "2026-10-03T10:00:00Z", "url": "k3", "diffHunk": "", "author": {"login": "me"}}]}},
          {"id": "T3", "isResolved": True, "isOutdated": False, "path": "z.py", "line": 1, "resolvedBy": {"login": "me"},
           "comments": {"nodes": [{"id": "K4", "body": "typo", "createdAt": "2026-10-04T08:00:00Z", "url": "k4", "diffHunk": "", "author": None}]}}]}}
seen = []


def handler(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/api/graphql", request.url.path
    body = json.loads(request.content)
    seen.append(body)
    q = body["query"]
    if "pullRequest(number" in q:
        return httpx.Response(200, json={"data": {"viewer": {"login": "me"}, "repository": {"pullRequest": PR if body["variables"]["number"] == 7 else None}}})
    if "addPullRequestReviewThreadReply" in q:
        return httpx.Response(200, json={"data": {"addPullRequestReviewThreadReply": {"comment": {"id": "NEW", "url": "https://gh/c/NEW"}}}})
    if "unresolveReviewThread" in q:
        return httpx.Response(200, json={"data": {"unresolveReviewThread": {"thread": {"id": body["variables"]["id"], "isResolved": False}}}})
    if "resolveReviewThread" in q:
        if body["variables"]["id"] == "DENIED":
            return httpx.Response(200, json={"data": None, "errors": [{"type": "FORBIDDEN", "message": "Resource not accessible by personal access token"}]})
        return httpx.Response(200, json={"data": {"resolveReviewThread": {"thread": {"id": body["variables"]["id"], "isResolved": True}}}})
    raise AssertionError(q)


def rest(request: httpx.Request) -> httpx.Response:
    assert request.url.path == "/api/v3/repos/org/a/issues/7/comments" and request.method == "POST"
    return httpx.Response(201, json={"id": 99, "html_url": "https://gh/org/a/pull/7#issuecomment-99"})


@pytest.fixture
def gh():
    def route(request):
        return handler(request) if request.url.path.endswith("/graphql") else rest(request)
    seen.clear()
    return GitHub(httpx.AsyncClient(base_url="https://gh/api/v3", transport=httpx.MockTransport(route)))


def test_the_graphql_address_for_github_com_and_enterprise_server():
    assert graphql_url("https://api.github.com") == "https://api.github.com/graphql"
    assert graphql_url("https://wwwin-github.cisco.com/api/v3/") == "https://wwwin-github.cisco.com/api/graphql"


async def test_the_conversation_has_the_description_threads_replies_and_resolved_state(gh):
    c = await gh.conversation("org/a", 7)
    pr = c["pr"]
    assert (pr["title"], pr["state"], pr["author"], pr["base"], pr["head"], pr["review_decision"]) == ("Add retry", "open", "me", "main", "feature/retry", "changes_requested")
    assert pr["labels"] == ["backend"] and pr["requested_reviewers"] == ["cy", "core-team"] and pr["body"].startswith("Adds a retry.\n\nCloses")
    kinds = [x["kind"] for x in c["timeline"]]
    assert kinds == ["comment", "review", "thread", "thread", "thread"]  # chronological; the empty "commented" review that only wraps threads is left out
    assert c["counts"] == {"threads": 3, "unresolved": 2, "needs_reply": 1}


async def test_what_needs_my_reply_is_an_unresolved_thread_whose_last_comment_is_not_mine(gh):
    t = {x["id"]: x for x in (await gh.conversation("org/a", 7))["timeline"] if x["kind"] == "thread"}
    assert t["T1"]["needs_reply"] is True and t["T1"]["resolved"] is False and t["T1"]["line"] == 7 and t["T1"]["diff"].endswith("+c")
    assert t["T2"]["needs_reply"] is False and t["T2"]["outdated"] is True and [c["by"] for c in t["T2"]["comments"]] == ["bob", "me"]  # I answered last
    assert t["T3"]["resolved"] is True and t["T3"]["resolved_by"] == "me" and t["T3"]["needs_reply"] is False
    assert t["T3"]["comments"][0]["by"] == "ghost"  # a deleted account


async def test_unknown_pull_request_and_bad_repo(gh):
    with pytest.raises(GitHubError, match="Not found"):
        await gh.conversation("org/a", 8)
    with pytest.raises(GitHubError, match="owner/name"):
        await gh.conversation("nonsense", 1)


async def test_reply_resolve_reopen_and_comment(gh):
    assert (await gh.reply_to_thread("T1", "done"))["comment_id"] == "NEW"
    assert seen[-1]["variables"] == {"id": "T1", "body": "done"}
    assert (await gh.set_thread_resolved("T1", True))["resolved"] is True
    assert (await gh.set_thread_resolved("T3", False))["resolved"] is False
    assert (await gh.comment_on_pr("org/a", 7, "thanks"))["url"].endswith("issuecomment-99")
    for bad in (gh.reply_to_thread("T1", "  "), gh.comment_on_pr("org/a", 7, "")):
        with pytest.raises(GitHubError, match="empty"):
            await bad


async def test_a_token_without_write_access_gets_a_plain_message(gh):
    with pytest.raises(GitHubError, match="needs write access"):
        await gh.set_thread_resolved("DENIED", True)


def test_the_three_write_tools_always_need_approval_whatever_their_names_say():
    for name in ("github_reply_to_review_thread", "github_set_review_thread_resolved", "github_comment_on_pull_request"):
        assert tp.is_read_only(name, None) is False  # even without the server's own hint
    assert tp.is_read_only("github_pull_request_conversation", None) in (True, False)


async def test_the_server_marks_the_write_tools_as_writes_and_the_conversation_as_read_only():
    from app.hub_mcp import github as srv
    tools = {t.name: t for t in await srv.mcp.list_tools()}
    assert tools["github_pull_request_conversation"].annotations.readOnlyHint is True
    for n in ("github_reply_to_review_thread", "github_set_review_thread_resolved", "github_comment_on_pull_request"):
        assert tools[n].annotations.readOnlyHint is False and tools[n].annotations.destructiveHint is False


def test_github_text_loses_its_noise_but_keeps_its_paragraphs():
    from app.hub_mcp.github_api import tidy
    raw = "\r\n\r\n<!-- Please describe the change -->\r\n\r\n## Summary   \r\n\r\n\r\n\r\nAdds a retry.\r\nSecond line.\r\n\r\n\r\n<!--\nmulti\nline\n-->\r\n\r\nCloses #3\r\n\r\n"
    assert tidy(raw) == "## Summary\n\nAdds a retry.\nSecond line.\n\nCloses #3"
    assert tidy(None) == "" and tidy("   \n\n  ") == "" and tidy("one") == "one"


async def test_the_conversation_carries_the_tidied_text(gh):
    PR["body"] = "<!-- template -->\n\n\n\nReal text\n\n\n\nMore"
    try:
        assert (await gh.conversation("org/a", 7))["pr"]["body"] == "Real text\n\nMore"
    finally:
        PR["body"] = "Adds a retry.\n\nCloses #3"
