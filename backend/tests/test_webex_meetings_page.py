"""The Webex Meetings page API: upcoming meetings with invitees, past meetings, participants and the AI summary (fake Meetings server)."""
import os
from datetime import datetime, timezone

import pytest

PW = "correct-horse-battery"
FAKE = os.path.join(os.path.dirname(__file__), "fakes", "fake_meetings_mcp.py")
NOW = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


@pytest.fixture(scope="module")
def meetings(client, admin):
    client.put("/api/settings", headers=admin, json={"values": {"allow_stdio_from_ui": True}})
    r = client.post("/api/plugins", headers=admin, json={"id": "meet-test", "name": "Meet Test", "enabled": True,
                    "config": {"transport": "stdio", "command": "python", "args": [FAKE]}})
    assert r.status_code == 201 and r.json()["status"] == "ready", r.text
    yield r.json()
    client.delete("/api/plugins/meet-test", headers=admin)
    client.delete("/api/settings/allow_stdio_from_ui", headers=admin)


@pytest.fixture(autouse=True)
def frozen(monkeypatch):
    import importlib
    monkeypatch.setattr(importlib.import_module("app.integrations.webex_meetings.router"), "now", lambda: NOW)


def test_the_integration_with_the_meetings_tools_gets_a_meetings_page_in_its_menu(client, admin, meetings):
    p = next(x for x in client.get("/api/plugins", headers=admin).json() if x["id"] == "meet-test")
    assert [m["page"] for m in p["menu"]] == ["webex_meetings_page"]


def test_upcoming_meetings_are_soonest_first_with_everything_a_card_shows(client, admin, meetings):
    r = client.get("/api/meetings/upcoming", headers=admin, params={"days": 14, "fresh": True})
    assert r.status_code == 200, r.text
    got = r.json()["meetings"]
    assert [m["title"] for m in got] == ["1:1 sync", "Sprint planning"]  # soonest first; the one in December is outside the window
    sprint = got[1]
    assert (sprint["start"], sprint["end"], sprint["duration_minutes"]) == ("2026-10-11T09:00:00Z", "2026-10-11T10:30:00Z", 90)
    assert sprint["host"] == {"name": "Dana", "email": "dana@x.com", "role": "host", "joined": ""}
    assert sprint["link"] == "https://webex.example/j/111" and sprint["number"] == "111" and sprint["state"] == "scheduled"
    assert [(p["name"], p["role"]) for p in sprint["participants"]] == [("Alex", "co-host"), ("Bo", "panelist"), ("cy@x.com", "")]  # a missing name falls back to the email
    assert sprint["participant_count"] == 3 and got[0]["duration_minutes"] == 30
    assert sprint["agenda"] == ""  # the server does not return one


def test_the_window_and_the_limit_decide_what_is_listed(client, admin, meetings):
    next_day = client.get("/api/meetings/upcoming", headers=admin, params={"days": 1, "fresh": True}).json()["meetings"]
    assert [m["title"] for m in next_day] == ["1:1 sync", "Sprint planning"]  # both start within 24 hours of "now" (12:00)
    assert client.get("/api/meetings/upcoming", headers=admin, params={"days": 60, "fresh": True}).json()["meetings"][-1]["title"] == "Too far ahead"
    one = client.get("/api/meetings/upcoming", headers=admin, params={"days": 60, "limit": 1, "fresh": True}).json()
    assert len(one["meetings"]) == 1 and one["warnings"] == []  # the "limited to max" note is not a warning for a person
    for bad in ({"days": 0}, {"days": 61}, {"limit": 0}, {"limit": 101}):
        assert client.get("/api/meetings/upcoming", headers=admin, params=bad).status_code == 422


def test_past_meetings_are_newest_first_and_only_the_ones_in_the_window(client, admin, meetings):
    got = client.get("/api/meetings/past", headers=admin, params={"days": 30, "fresh": True}).json()["meetings"]
    assert [m["title"] for m in got] == ["Design review", "Retro"] and [m["id"] for m in got] == ["P1", "P2"]  # the one from August is too old
    assert got[0]["duration_minutes"] == 60 and got[1]["duration_minutes"] == 45 and got[0]["state"] == "ended" and got[0]["host"]["name"] == "Dana"
    assert [m["title"] for m in client.get("/api/meetings/past", headers=admin, params={"days": 90, "fresh": True}).json()["meetings"]][-1] == "Long ago"


def test_participants_of_a_past_meeting_with_roles_and_join_times(client, admin, meetings):
    r = client.get("/api/meetings/P1/participants", headers=admin)
    assert r.status_code == 200 and r.json()["total"] == 2
    assert [(p["name"], p["role"], p["joined"]) for p in r.json()["participants"]] == [("Dana", "host", "2026-10-09T10:01:00Z"), ("Alex", "attendee", "2026-10-09T10:05:00Z")]
    assert client.get("/api/meetings/nope/participants", headers=admin).status_code == 502  # Webex said no: shown as a message, not a crash


def test_the_ai_summary_when_there_is_one_and_a_clear_reason_when_there_is_not(client, admin, meetings):
    s = client.get("/api/meetings/P1/summary", headers=admin).json()
    assert s == {"available": True, "notes": "We agreed on the new layout.", "action_items": ["Alex: update the mockups", "Dana: share the notes"], "message": ""}
    none = client.get("/api/meetings/P2/summary", headers=admin).json()
    assert none["available"] is False and "AI Assistant" in none["message"] and none["notes"] == "" and none["action_items"] == []
    assert client.get("/api/meetings/P3/summary", headers=admin).status_code == 502  # any other Webex error is reported


def test_a_list_is_kept_for_a_few_minutes_and_fresh_asks_again(client, admin, meetings):
    first = client.get("/api/meetings/upcoming", headers=admin, params={"days": 7, "fresh": True}).json()
    import importlib
    mod = importlib.import_module("app.integrations.webex_meetings.router")
    assert mod.CACHE_SECONDS == 300
    again = client.get("/api/meetings/upcoming", headers=admin, params={"days": 7}).json()
    assert again == first


def test_only_admins_and_only_with_a_connected_meetings_integration(client, admin, meetings):
    client.post("/api/users", headers=admin, json={"email": "meetbob@example.com", "password": PW})
    bob = hdr(client.post("/api/auth/login", json={"email": "meetbob@example.com", "password": PW}).json()["access_token"])
    assert client.get("/api/meetings/upcoming", headers=bob).status_code == 403 and client.get("/api/meetings/upcoming").status_code == 401
    client.post("/api/plugins/meet-test/disable", headers=admin)
    try:
        r = client.get("/api/meetings/upcoming", headers=admin)
        assert r.status_code == 409 and "Webex Meetings" in r.json()["detail"]
    finally:
        client.post("/api/plugins/meet-test/enable", headers=admin)
