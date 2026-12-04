"""The GitHub pages API: repositories, pull requests and review comments through the integration's github_* tools (fake server)."""
import os

import pytest

PW = "correct-horse-battery"
FAKE = os.path.join(os.path.dirname(__file__), "fakes", "fake_github_mcp.py")


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


@pytest.fixture(scope="module")
def gh(client, admin):
    client.put("/api/settings", headers=admin, json={"values": {"allow_stdio_from_ui": True}})
    out = []
    for pid in ("github-test", "github-test-2"):  # two connected copies, like github.com and Enterprise
        r = client.post("/api/plugins", headers=admin, json={"id": pid, "name": f"GH {pid}", "enabled": True,
                        "config": {"transport": "stdio", "command": "python", "args": [FAKE]}})
        assert r.status_code == 201 and r.json()["status"] == "ready", r.text
        out.append(r.json())
    yield out
    for pid in ("github-test", "github-test-2"):
        client.delete(f"/api/plugins/{pid}", headers=admin)
    client.delete("/api/settings/allow_stdio_from_ui", headers=admin)


def test_each_connected_copy_gets_the_three_github_pages(client, admin, gh):
    for p in (x for x in client.get("/api/plugins", headers=admin).json() if x["id"].startswith("github-test")):
        assert [m["page"] for m in p["menu"]] == ["github_repos", "github_prs", "github_reviews"]


def test_repositories(client, admin, gh):
    r = client.get("/api/github/repositories", headers=admin, params={"plugin": "github-test", "include_archived": "true", "fresh": "true"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["login"] == "me" and body["repositories"][0]["name"] == "org/a" and body["repositories"][0]["archived"] is True


def test_pull_requests_pass_the_filters_on(client, admin, gh):
    r = client.get("/api/github/pulls", headers=admin, params={"plugin": "github-test-2", "relation": "reviewed", "state": "merged", "limit": 5, "fresh": "true"})
    assert r.status_code == 200, r.text
    assert r.json()["pull_requests"][0]["title"] == "Add retry (reviewed/merged/5)"
    assert client.get("/api/github/pulls", headers=admin, params={"relation": "nonsense"}).status_code == 422
    assert client.get("/api/github/pulls", headers=admin, params={"state": "nonsense"}).status_code == 422


def test_review_comments_both_directions(client, admin, gh):
    for scope in ("on_my_prs", "by_me"):
        r = client.get("/api/github/reviews", headers=admin, params={"scope": scope, "days": 7, "fresh": "true"})
        assert r.status_code == 200, r.text
        item = r.json()["results"][0]["feedback"][0]
        assert item["text"] == f"{scope}/7" and item["file"] == "x.py" and item["line"] == 7
    assert client.get("/api/github/reviews", headers=admin, params={"scope": "x"}).status_code == 422


def test_an_unknown_or_not_github_integration_is_refused_clearly(client, admin, gh):
    r = client.get("/api/github/repositories", headers=admin, params={"plugin": "nope"})
    assert r.status_code == 409 and "not a connected GitHub integration" in r.json()["detail"]


def test_the_pages_are_admin_only(client, admin, gh):
    assert client.get("/api/github/repositories").status_code == 401


def test_the_conversation_of_a_pull_request(client, admin, gh):
    r = client.get("/api/github/pull", headers=admin, params={"repo": "org/a", "number": 7, "plugin": "github-test"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["viewer"] == "me" and body["pr"]["title"] == "Add retry" and body["counts"]["needs_reply"] == 1
    t = body["timeline"][0]
    assert (t["kind"], t["id"], t["path"], t["line"], t["needs_reply"], t["comments"][0]["text"]) == ("thread", "T1", "x.py", 7, True, "rename this")
    assert client.get("/api/github/pull", headers=admin, params={"repo": "nonsense", "number": 7}).status_code == 422
    assert client.get("/api/github/pull", headers=admin, params={"repo": "org/a", "number": 0}).status_code == 422


def test_every_write_needs_confirm_and_then_posts_exactly_what_was_given(client, admin, gh):
    cases = [("/api/github/pull/reply", {"thread_id": "T1", "body": "Done"}, "reply:T1:Done"),
             ("/api/github/pull/resolve", {"thread_id": "T1", "resolved": True}, "T1"),
             ("/api/github/pull/comment", {"repo": "org/a", "number": 7, "body": "Thanks"}, "comment:org/a#7:Thanks")]
    for path, payload, expect in cases:
        asked = client.post(path, headers=admin, params={"plugin": "github-test"}, json=payload)
        assert asked.status_code == 409 and asked.json()["detail"]["needs_confirmation"] is True, path  # nothing is posted without an explicit yes
        done = client.post(path, headers=admin, params={"plugin": "github-test"}, json={**payload, "confirm": True})
        assert done.status_code == 200 and done.json()["ok"] is True and done.json()["url"] == expect, (path, done.text)
    reopened = client.post("/api/github/pull/resolve", headers=admin, params={"plugin": "github-test"}, json={"thread_id": "T1", "resolved": False, "confirm": True})
    assert reopened.json()["resolved"] is False


def test_empty_text_and_bad_repo_are_refused_before_anything_is_sent(client, admin, gh):
    assert client.post("/api/github/pull/reply", headers=admin, json={"thread_id": "T1", "body": "", "confirm": True}).status_code == 422
    assert client.post("/api/github/pull/comment", headers=admin, json={"repo": "x", "number": 1, "body": "hi", "confirm": True}).status_code == 422


def test_the_write_endpoints_are_admin_only(client, gh):
    assert client.post("/api/github/pull/reply", json={"thread_id": "T1", "body": "x", "confirm": True}).status_code == 401
