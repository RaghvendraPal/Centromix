"""Test harness page: the real Attention page with the backend replaced by an in-memory fake."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from views import attention

ITEMS = [
    {"id": "i1", "source": "jira-bridge", "kind": "due", "title": "ABC-1 Fix login", "detail": "Overdue since 2026-10-09 · Assigned to you",
     "why": "Overdue and blocks the release: fix or move the date.", "priority": 90, "status": "new", "snoozed_until": None, "activity_at": "2026-10-10T08:00:00Z",
     "meta": {"issue_key": "ABC-1", "url": "https://jira.example/browse/ABC-1", "due": "2026-10-09", "status": "In Progress"}, "first_seen": "2026-10-10T08:00:00Z", "last_seen": "2026-10-11T08:00:00Z"},
    {"id": "i2", "source": "webex", "kind": "mention", "title": "ann mentioned you in Team Alpha", "detail": "[Oct 10 09:00] ann: can you check?",
     "why": "", "priority": 80, "status": "seen", "snoozed_until": None, "activity_at": "2026-10-10T09:00:00Z",
     "meta": {"space": "Team Alpha", "space_id": "S1", "from_email": "ann@x.com"}, "first_seen": "2026-10-10T09:00:00Z", "last_seen": "2026-10-11T08:00:00Z"},
    {"id": "i3", "source": "jira-bridge", "kind": "watching", "title": "XYZ-9 Update docs", "detail": "Updated recently on an issue you watch", "why": "",
     "priority": 30, "status": "seen", "snoozed_until": None, "activity_at": "2026-10-11T07:00:00Z", "meta": {"issue_key": "XYZ-9", "due": "", "status": "Blocked"}, "first_seen": "2026-10-11T07:00:00Z", "last_seen": "2026-10-11T08:00:00Z"},
]
st.session_state.setdefault("items", [dict(i) for i in ITEMS])
log = st.session_state.setdefault("calls", [])


def status():
    d = st.session_state.get("status_override") or {}
    items = st.session_state["items"]
    return {"enabled": True, "interval_minutes": 15, "last_started": "2026-10-11T08:00:00Z", "last_finished": "2026-10-11T08:00:00Z", "ok": True,
            "summary": {}, "open": len(items), "new": sum(1 for i in items if i["status"] == "new"), **d}


def fake_get(path, **p):
    log.append(("GET", path))
    if path == "/api/attention/status":
        return status()
    if path == "/api/plugins":
        return st.session_state.get("plugins_override", [{"id": "jira-bridge", "name": "Jira & Confluence (full tool set)"}, {"id": "webex", "name": "Webex"}])
    return sorted(st.session_state["items"], key=lambda i: i["activity_at"], reverse=True)  # like the API: newest activity first


def fake_post(path, json=None, **kw):
    log.append(("POST", path, json))
    if path == "/api/attention/seen":
        for i in st.session_state["items"]:
            i["status"] = "seen"
    elif path in ("/api/attention/done", "/api/attention/snooze"):
        st.session_state["items"] = [i for i in st.session_state["items"] if i["id"] not in json["ids"]]
    elif path == "/api/attention/scan":
        return status()
    elif path == "/api/notifications/seen":
        return {"latest": 0, "last_seen": 0, "unseen": 0, "items": []}
    return {"ok": True}


api.get, api.post = fake_get, fake_post
st.session_state.setdefault("_pages", {})
from datetime import date
attention._today = lambda: date(2026, 10, 11)
attention.render()
