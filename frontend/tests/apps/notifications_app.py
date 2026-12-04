"""Test harness: the notification bell with the backend replaced by a small in-memory feed."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from views import notifications

st.session_state.setdefault("user", {"role": "admin", "email": "a@x.com"})
st.session_state.setdefault("access_token", "t")
calls = st.session_state.setdefault("calls", [])
SRC = ["Jira & Confluence", "GitHub", "Webex", "Webex Meetings", "Other tool"]
N = lambda i, title, seen=False, app="Jira & Confluence": {"id": i, "created_at": "2026-10-13T08:00:00Z", "source": app.lower(), "source_name": app, "kind": "assigned",  # noqa: E731
                                  "title": title, "detail": "Assigned to you", "priority": 60, "url": "https://j/x", "reason": "new", "seen": seen}
st.session_state.setdefault("feed", {"latest": 5, "last_seen": 3, "unseen": 2, "items": []})


def fake_get(path, **p):
    calls.append(("GET", path, dict(p)))
    if st.session_state.get("fail"):
        raise api.ApiError(500, "down")
    f = st.session_state["feed"]
    if p.get("recent"):
        return {**f, "items": [N(5, "ABC-5 Fix login"), N(4, "org/alpha#7 Add retry", app="GitHub"), N(3, "ABC-4 Docs", seen=True)]}
    if "after" in p:
        return {**f, "items": [N(i, f"new {i}", app=SRC[i % 5]) for i in range(p["after"] + 1, f["latest"] + 1)]}
    return {**f, "items": []}


def fake_post(path, json=None, **kw):
    calls.append(("POST", path, json))
    st.session_state["feed"] = {**st.session_state["feed"], "unseen": 0, "last_seen": st.session_state["feed"]["latest"]}
    return st.session_state["feed"]


api.get, api.post = fake_get, fake_post
notifications.watch(None)
