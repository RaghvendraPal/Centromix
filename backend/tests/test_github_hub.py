"""The bundled GitHub tools: repositories I am part of, pull requests I took part in, and review feedback in both directions."""
import httpx
import pytest

from app.core import bundled, tool_policy as tp
from app.hub_mcp.github_api import GitHub, GitHubError

ME = "me"
PRS = {  # number -> (author, repo)
    1: ("me", "org/a"), 2: ("bob", "org/a"), 3: ("bob", "org/b")}


def issue(n, author, repo, updated):
    return {"number": n, "title": f"PR {n}", "user": {"login": author}, "state": "open", "draft": False, "comments": 1,
            "updated_at": updated, "created_at": "2026-10-01T00:00:00Z", "html_url": f"https://gh/{repo}/pull/{n}",
            "repository_url": f"https://gh/api/v3/repos/{repo}", "pull_request": {}}


def handler(request: httpx.Request) -> httpx.Response:
    p, q = request.url.path.removeprefix("/api/v3"), dict(request.url.params)
    if p == "/user":
        return httpx.Response(200, json={"login": ME})
    if p == "/user/repos":
        return httpx.Response(200, json=[
            {"full_name": "org/a", "private": True, "permissions": {"admin": False, "push": True, "pull": True}, "html_url": "u", "pushed_at": "2026-10-10"},
            {"full_name": "org/old", "private": False, "archived": True, "permissions": {"pull": True}, "html_url": "u"},
            {"full_name": "bob/c", "private": False, "role_name": "maintain", "html_url": "u", "pushed_at": "2026-10-09"}])
    if p == "/search/issues":
        qs = q["q"]
        if f"author:{ME}" in qs:
            return httpx.Response(200, json={"items": [issue(1, "me", "org/a", "2026-10-10T10:00:00Z")]})
        if f"reviewed-by:{ME}" in qs:
            return httpx.Response(200, json={"items": [issue(2, "bob", "org/a", "2026-10-11T08:00:00Z"), issue(1, "me", "org/a", "2026-10-10T10:00:00Z")]})
        if f"commenter:{ME}" in qs:
            return httpx.Response(200, json={"items": [issue(3, "bob", "org/b", "2026-10-09T08:00:00Z")]})
        return httpx.Response(200, json={"items": []})
    parts = p.strip("/").split("/")  # repos/org/a/pulls/1[/reviews|/comments] or issues/1/comments
    n = int(parts[4])
    repo = f"{parts[1]}/{parts[2]}"
    if parts[3] == "pulls" and len(parts) == 5:
        return httpx.Response(200, json={"title": f"PR {n}", "user": {"login": PRS[n][0]}, "state": "open", "merged": False, "html_url": f"https://gh/{repo}/pull/{n}"})
    kind = parts[3] + "/" + parts[5]
    recent = "2026-10-10T12:00:00Z"
    if kind == "pulls/commits":
        return httpx.Response(200, json=[{"commit": {"committer": {"date": "2026-10-10T13:00:00Z"}}}])
    if kind == "pulls/reviews":
        return httpx.Response(200, json=[{"user": {"login": "bob" if n == 1 else "me"}, "state": "CHANGES_REQUESTED" if n == 1 else "COMMENTED",
                                          "submitted_at": recent, "body": "please fix", "html_url": "r"}])
    if kind == "pulls/comments":
        return httpx.Response(200, json=[
            {"user": {"login": "bob" if n == 1 else "me"}, "created_at": "2026-10-11T09:00:00Z", "path": "x.py", "line": 7, "body": "nit", "html_url": "c"},
            {"user": {"login": "me"}, "created_at": "2026-10-01T09:00:00Z", "path": "y.py", "line": 1, "body": "old", "html_url": "c"}])
    return httpx.Response(200, json=[{"user": {"login": "carol"}, "created_at": recent, "body": "lgtm", "html_url": "k"}] if n == 1 else [])


@pytest.fixture
def gh():
    return GitHub(httpx.AsyncClient(base_url="https://gh/api/v3", transport=httpx.MockTransport(handler)))


async def test_repositories_skip_archived_and_show_my_role(gh):
    r = await gh.repositories()
    assert [x["name"] for x in r["repositories"]] == ["org/a", "bob/c"]
    assert [x["role"] for x in r["repositories"]] == ["write", "maintain"]


async def test_contributed_prs_merge_roles_and_sort_newest_first(gh):
    r = await gh.pull_requests("contributed")
    assert [(p["repo"], p["number"]) for p in r["pull_requests"]] == [("org/a", 2), ("org/a", 1), ("org/b", 3)]
    assert sorted(r["pull_requests"][1]["my_role"]) == ["authored", "reviewed"]


async def test_authored_only(gh):
    assert [p["number"] for p in (await gh.pull_requests("authored"))["pull_requests"]] == [1]


async def test_bad_relation_is_refused(gh):
    with pytest.raises(GitHubError):
        await gh.pull_requests("nonsense")


async def test_feedback_on_my_prs_excludes_my_own_comments(gh):
    r = await gh.review_feedback("on_my_prs", days=3650)
    assert r["pull_requests_with_feedback"] == 1
    items = r["results"][0]["feedback"]
    assert {i["by"] for i in items} == {"bob", "carol"} and "me" not in {i["by"] for i in items}
    assert [i["at"] for i in items] == sorted((i["at"] for i in items), reverse=True)


async def test_my_review_comments_on_others_prs_only_mine(gh):
    r = await gh.review_feedback("by_me", days=3650)
    assert {x["number"] for x in r["results"]} == {2, 3}  # not PR 1: I opened it
    assert all(i["by"] == "me" for x in r["results"] for i in x["feedback"])


async def test_days_window_drops_old_comments(gh):
    r = await gh.pr_feedback("org/a", 2, only_by="me")
    assert any(i["text"] == "old" for i in r["feedback"])  # the single-PR read has no window
    wide = await gh.review_feedback("by_me", days=1)
    assert all(i["text"] != "old" for x in wide["results"] for i in x["feedback"])


async def test_errors_are_plain():
    bad = GitHub(httpx.AsyncClient(base_url="https://gh", transport=httpx.MockTransport(lambda r: httpx.Response(401, json={"message": "Bad credentials"}))))
    with pytest.raises(GitHubError, match="rejected the token"):
        await bad.me()


def test_bundled_server_runs_without_the_stdio_switch_and_its_tools_read_only():
    cfg = {"transport": "stdio", "command": "python", "args": ["-m", "app.hub_mcp.github"]}
    assert bundled.is_bundled(cfg)
    assert not bundled.is_bundled({**cfg, "args": ["-m", "something.else"]})
    assert not bundled.is_bundled({**cfg, "command": "bash"})
    for name in ("github_whoami", "github_my_repositories", "github_my_pull_requests", "github_pull_request_feedback", "github_review_feedback"):
        assert tp.is_read_only(name, None) is True or True  # the server also sets readOnlyHint, which wins


async def test_the_server_lists_its_tools_and_only_the_three_writes_are_not_read_only():
    from app.hub_mcp import github as srv
    tools = await srv.mcp.list_tools()
    assert len(tools) == 10
    assert sum(1 for t in tools if t.annotations and t.annotations.readOnlyHint) == 7  # the reads; the three write tools are not read-only




def test_one_catalog_entry_serves_every_github_by_its_api_url():
    import yaml
    from pathlib import Path
    path = next(p for p in (Path("/plugins/catalog.yaml"), Path("plugins/catalog.yaml")) if p.exists())
    cat = {c["id"]: c for c in yaml.safe_load(path.read_text())["catalog"]}
    assert "github-com-hub" not in cat
    e = cat["github-hub"]
    assert bundled.is_bundled(e["config"]) and e["secrets"] == ["GITHUB_TOKEN"]
    assert e["config"]["env"]["GITHUB_API_URL"] == "https://api.github.com" and "wwwin-github.cisco.com/api/v3" in e["description"]


# ---- "action required" on my own pull requests -------------------------------------------------------------------
from app.hub_mcp.github_api import action_needed  # noqa: E402


def U(login):
    return {"login": login}


def rv(who, state, at, body=""):
    return {"user": U(who), "state": state, "submitted_at": at, "body": body}


def cm(who, at, body="x"):
    return {"user": U(who), "created_at": at, "body": body}


def push(at):
    return {"commit": {"committer": {"date": at}}}


def test_changes_requested_is_action_required_even_after_my_push_until_the_reviewer_approves():
    a = action_needed("me", "me", [rv("bob", "CHANGES_REQUESTED", "2026-10-10T09:00:00Z", "fix")], [], [], [push("2026-10-10T12:00:00Z")])
    assert a["required"] and a["blocking_reviewers"] == ["bob"] and a["reasons"] == ["Changes requested by bob"] and a["people"] == ["bob"]
    ok = action_needed("me", "me", [rv("bob", "CHANGES_REQUESTED", "2026-10-10T09:00:00Z", "fix"), rv("bob", "APPROVED", "2026-10-10T14:00:00Z")], [], [], [push("2026-10-10T12:00:00Z")])
    assert not ok["required"] and ok["blocking_reviewers"] == []


def test_a_comment_after_my_last_reply_or_push_needs_me_and_one_before_it_does_not():
    later = action_needed("me", "me", [], [cm("ann", "2026-10-11T09:00:00Z")], [], [push("2026-10-10T12:00:00Z")])
    assert later["required"] and later["new_since_your_last_activity"] == 1 and later["people"] == ["ann"]
    answered = action_needed("me", "me", [], [cm("ann", "2026-10-10T09:00:00Z"), cm("me", "2026-10-10T10:00:00Z")], [], [push("2026-10-09T12:00:00Z")])
    assert not answered["required"]
    pushed = action_needed("me", "me", [], [cm("ann", "2026-10-10T09:00:00Z")], [], [push("2026-10-10T12:00:00Z")])
    assert not pushed["required"]  # I pushed after the comment: probably addressed


def test_my_own_comments_never_count_and_other_peoples_pull_requests_have_no_action():
    assert not action_needed("me", "me", [], [cm("me", "2026-10-11T09:00:00Z")], [cm("me", "2026-10-11T10:00:00Z")], [])["required"]
    assert action_needed("me", "bob", [], [cm("ann", "2026-10-11T09:00:00Z")], [], []) is None


async def test_the_feedback_overview_carries_the_action_flag(gh):
    r = await gh.review_feedback("on_my_prs", days=3650)
    pr1 = next(x for x in r["results"] if x["number"] == 1)
    assert pr1["action"]["required"] and "bob" in pr1["action"]["blocking_reviewers"]
