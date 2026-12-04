"""The Jira Issues page API: cards' worth of detail, views, the email view, scrum team, comments (fake mcp-atlassian)."""
import os
from urllib.parse import quote

import pytest

from app.integrations.jira.router import _from_description, build_jql

PW = "correct-horse-battery"
FAKE = os.path.join(os.path.dirname(__file__), "fakes", "fake_jira_mcp.py")


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


@pytest.fixture(scope="module")
def jira(client, admin):
    client.put("/api/settings", headers=admin, json={"values": {"allow_stdio_from_ui": True}})
    r = client.post("/api/plugins", headers=admin, json={"id": "jira-test", "name": "Jira Test", "enabled": True,
                    "config": {"transport": "stdio", "command": "python", "args": [FAKE]}})
    assert r.status_code == 201 and r.json()["status"] == "ready", r.text
    yield r.json()
    client.delete("/api/plugins/jira-test", headers=admin)
    client.delete("/api/settings/allow_stdio_from_ui", headers=admin)


def get(client, admin, **params):
    return client.get("/api/jira/issues", headers=admin, params=params)


def test_a_plugin_with_the_jira_search_tool_gets_the_issues_page_in_its_menu(client, admin, jira):
    p = next(x for x in client.get("/api/plugins", headers=admin).json() if x["id"] == "jira-test")
    assert [m["page"] for m in p["menu"]] == ["jira_issues", "jira_assigned"]


def test_each_issue_carries_everything_a_card_shows(client, admin, jira):
    r = get(client, admin)
    assert r.status_code == 200, r.text
    body = r.json()
    one, two = body["issues"]
    assert (one["key"], one["summary"], one["url"]) == ("ABC-1", "Fix login redirect", "https://jira.example/browse/ABC-1")
    assert (one["status"], one["status_category"], one["priority"], one["issue_type"]) == ("In Progress", "In Progress", "High", "Bug")
    assert one["assignee"] == {"name": "Alex", "email": "alex@x.com"} and one["reporter"]["name"] == "Bo"
    assert one["due"] == "2026-10-12" and one["labels"] == ["auth", "p1"] and one["scrum_team"] == "Phoenix"
    assert one["description"].startswith("Users bounce back")
    # acceptance criteria: from the description's section when there is no field value ...
    assert one["acceptance_criteria"] == "* Login redirects to the dashboard\n* No loop on expired sessions"
    # ... and from the Acceptance Criteria custom field (not the z_ one) when there is
    assert two["acceptance_criteria"] == "- every admin action is recorded" and two["scrum_team"] == "" and two["due"] == ""
    assert [c["body"] for c in one["comments"]] == ["Found the cause", "Looking into it"] and one["comment_count"] == 2  # newest first
    assert one["comments"][0]["author"] == "Alex" and two["comments"] == [] and two["comment_count"] == 0
    assert body["total"] == 2 and body["next_page_token"] == "tok-2"


def test_every_view_sorts_newest_activity_first(client, admin, jira):
    r = get(client, admin).json()
    assert r["jql"] == "assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC"
    for view in ("assigned", "watching", "reported", "recent"):
        assert get(client, admin, view=view).json()["jql"].endswith("ORDER BY updated DESC")  # newest activity first in every view


def test_views_text_filter_custom_jql_and_bad_input():
    assert build_jql("watching", "", "") == "watcher = currentUser() AND statusCategory != Done ORDER BY updated DESC"
    assert build_jql("reported", "", "") == "reporter = currentUser() ORDER BY updated DESC"
    assert "updated >= -14d" in build_jql("recent", "", "")
    q = build_jql("assigned", 'login "bug" \\ x', "")
    assert q == '(assignee = currentUser() AND statusCategory != Done) AND text ~ "login \\"bug\\" \\\\ x" ORDER BY updated DESC'
    assert build_jql("custom", "", "project = ABC") == "project = ABC ORDER BY updated DESC"  # sorted newest first when no order was given
    assert build_jql("custom", "", "project = ABC ORDER BY created ASC") == "project = ABC ORDER BY created ASC"  # the user's own order is respected
    from fastapi import HTTPException
    for bad in (("custom", "", ""), ("nope", "", ""), ("assignee", "", "")):
        with pytest.raises(HTTPException) as e:
            build_jql(*bad)
        assert e.value.status_code == 422


def test_listing_by_email_finds_the_person_first_and_can_include_closed_issues(client, admin, jira):
    r = get(client, admin, email="dana@x.com")
    assert r.status_code == 200 and r.json()["jql"] == 'assignee = "acc-Dana" AND statusCategory != Done ORDER BY updated DESC'
    r = get(client, admin, email="dana@x.com", include_done=True)
    assert r.json()["jql"] == 'assignee = "acc-Dana" ORDER BY updated DESC'
    r = get(client, admin, email="dana@x.com", q="audit")
    assert r.json()["jql"] == '(assignee = "acc-Dana" AND statusCategory != Done) AND text ~ "audit" ORDER BY updated DESC'  # search narrows the list too


def test_an_unknown_or_malformed_email_is_explained(client, admin, jira):
    r = get(client, admin, email="nobody@x.com")
    assert r.status_code == 422 and "No Jira user was found for nobody@x.com" in r.json()["detail"]
    r = get(client, admin, email="not-an-email")
    assert r.status_code == 422 and "email address" in r.json()["detail"]


def test_more_results_use_the_page_token(client, admin, jira):
    r = get(client, admin, page_token="tok-2").json()
    assert r["next_page_token"] == ""  # the fake has no third page
    assert get(client, admin, limit=0).status_code == 422 and get(client, admin, limit=51).status_code == 422


def test_one_issue_and_key_checks(client, admin, jira):
    r = client.get("/api/jira/issues/ABC-1", headers=admin)
    assert r.status_code == 200 and r.json()["scrum_team"] == "Phoenix" and r.json()["comment_count"] == 2
    assert client.get("/api/jira/issues/not-a-key", headers=admin).status_code == 422
    assert client.get("/api/jira/issues/abc-1", headers=admin).status_code == 422


def test_commenting_needs_confirmation_then_posts_and_returns_the_refreshed_issue(client, admin, jira):
    url = "/api/jira/issues/ABC-2/comments"
    r = client.post(url, headers=admin, json={"body": "Looks good"})
    assert r.status_code == 409 and r.json()["detail"]["needs_confirmation"] is True  # nothing was posted
    assert client.get("/api/jira/issues/ABC-2", headers=admin).json()["comment_count"] == 0
    r = client.post(url, headers=admin, json={"body": "Looks good", "confirm": True})
    assert r.status_code == 200 and r.json()["ok"] is True
    issue = r.json()["issue"]
    assert issue["comment_count"] == 1 and issue["comments"][0]["body"] == "Looks good" and issue["comments"][0]["author"] == "Alex"
    assert client.post(url, headers=admin, json={"body": "", "confirm": True}).status_code == 422
    assert client.post("/api/jira/issues/bad/comments", headers=admin, json={"body": "x", "confirm": True}).status_code == 422


def test_only_admins_and_only_connected_jira_integrations(client, admin, jira):
    client.post("/api/users", headers=admin, json={"email": "jirabob@example.com", "password": PW})
    bob = hdr(client.post("/api/auth/login", json={"email": "jirabob@example.com", "password": PW}).json()["access_token"])
    assert client.get("/api/jira/issues", headers=bob).status_code == 403 and client.get("/api/jira/issues").status_code == 401
    r = client.get("/api/jira/issues", headers=admin, params={"plugin": "webex"})  # not a Jira integration
    assert r.status_code == 409 and "jira_search" in r.json()["detail"]


def test_the_acceptance_criteria_section_is_found_in_the_usual_formats():
    assert _from_description("Intro\n\nh3. Acceptance Criteria\n* a\n* b\n\nh3. Notes\nx") == "* a\n* b"
    assert _from_description("Intro\n## Acceptance Criteria\n- one\n- two\n## Other\nz") == "- one\n- two"
    assert _from_description("**Acceptance Criteria:**\n1. first\n2. second\n**Notes:**\nz") == "1. first\n2. second"
    assert _from_description("Acceptance criteria\nGiven X when Y then Z") == "Given X when Y then Z"
    assert _from_description("No such section here") == ""


# ---- rich text, timestamps, stray lines ----------------------------------------------------------------------------------
def test_rich_text_acceptance_criteria_is_turned_into_readable_text():
    from app.integrations.jira.router import _text
    doc = {"type": "doc", "version": 1, "content": [
        {"type": "heading", "attrs": {"level": 3}, "content": [{"type": "text", "text": "Goals"}]},
        {"type": "paragraph", "content": [{"type": "text", "text": "Every case is "}, {"type": "text", "text": "converted", "marks": [{"type": "strong"}]},
                                          {"type": "text", "text": " or logged, see "}, {"type": "inlineCard", "attrs": {"url": "https://j/browse/CXA-1"}}]},
        {"type": "bulletList", "content": [
            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "first"}]},
                                             {"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "nested"}]}]}]}]},
            {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "second"}, {"type": "hardBreak"}, {"type": "text", "text": "line two"}]}]}]},
        {"type": "orderedList", "attrs": {"order": 1}, "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "step"}]}]},
                                                                   {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "mention", "attrs": {"text": "@Ann"}}]}]}]},
        {"type": "mediaSingle", "content": [{"type": "media", "attrs": {"alt": "shot.png"}}]},
        {"type": "table", "content": [{"type": "tableRow", "content": [{"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]}]},
                                                                      {"type": "tableCell", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "b"}]}]}]}]},
    ]}
    want = ("Goals\nEvery case is converted or logged, see https://j/browse/CXA-1\n• first\n  • nested\n• second\nline two\n1. step\n2. @Ann\n"
            "[attachment: shot.png]\na | b")
    assert _text(doc) == want
    assert _text({"value": doc}) == want  # the field wraps it in {"value": ...}: same result
    assert "{'type'" not in _text({"value": doc})  # never the raw structure


def test_plain_option_and_team_values_still_work():
    from app.integrations.jira.router import _text
    assert _text({"value": "Phoenix"}) == "Phoenix" and _text({"name": "CXA - BionX"}) == "CXA - BionX" and _text({"title": "T"}) == "T"
    assert _text([{"value": "a"}, {"value": "b"}]) == "a, b" and _text(None) == "" and _text("plain") == "plain"


def test_jira_timestamps_in_every_shape_become_iso_utc():
    from app.integrations.jira.router import iso
    assert iso("2026-10-09 21:41:16 IST") == "2026-10-09T16:11:16Z"  # India Standard Time is UTC+5:30
    assert iso("2026-10-10T09:00:00.000+0000") == "2026-10-10T09:00:00Z" and iso("2026-10-10T09:00:00.000+05:30") == "2026-10-10T03:30:00Z"
    assert iso("2026-10-10 09:00:00 PDT") == "2026-10-10T16:00:00Z" and iso("2026-10-10T09:00:00Z") == "2026-10-10T09:00:00Z"
    assert iso("2026-10-10 09:00:00 XYZ") == "2026-10-10 09:00:00 XYZ"  # an unknown zone: shown as it is, never guessed
    assert iso("") == "" and iso("garbage") == "garbage"


def test_stray_line_breaks_around_links_and_keys_are_joined():
    from app.integrations.jira.router import tidy
    raw = "scope was delivered in\nCXA-115507\n.\nReference: Follow-up to\nCXA-115507\n(https://j/browse/CXA-115507), now Closed/Done.\n\nNew paragraph\n* item"
    assert tidy(raw) == ("scope was delivered in CXA-115507.\nReference: Follow-up to CXA-115507 (https://j/browse/CXA-115507), now Closed/Done.\n\n"
                         "New paragraph\n* item")


def test_the_issue_api_returns_readable_text_and_iso_times_for_a_rich_text_field(client, admin, jira):
    r = client.get("/api/jira/issues/ABC-2", headers=admin).json()
    assert r["updated"].endswith("Z") and r["created"].endswith("Z") and r["acceptance_criteria"] == "- every admin action is recorded"
