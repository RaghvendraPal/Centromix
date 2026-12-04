"""Test harness page: the real Chat page with the backend replaced by an in-memory fake of the sessions API."""
import re
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from datetime import datetime

from views import chat

PROVIDERS = [{"id": "circuit", "label": "Circuit", "active": True}, {"id": "openai", "label": "OpenAI", "active": False},
             {"id": "anthropic", "label": "Anthropic (Claude)", "active": False}]
db = st.session_state.setdefault("db", {
    "s1": {"id": "s1", "title": "Release notes", "provider": "openai", "updated_at": "2026-10-10T10:00:00", "pending": None, "routes": {"0": {"agents": ["jira"], "labels": ["Jira agent"], "skills": ["jira-close"], "skill_labels": ["Jira: close issues"], "reason": "asks about issues", "mode": "routed", "masked": 2}},
           "messages": [{"role": "user", "content": "draft the release notes"},
                        {"role": "assistant", "content": [{"type": "text", "text": "Here is a draft."}]}]},
    "s2": {"id": "s2", "title": "Jira triage", "provider": "circuit", "updated_at": "2026-10-09T10:00:00", "pending": None,
           "messages": [{"role": "user", "content": "what is open?"}, {"role": "assistant", "content": [{"type": "text", "text": "3 issues."}]}]},
    "s3": {"id": "s3", "title": "Close ABC-1", "provider": "circuit", "updated_at": "2026-10-11T08:00:00", "routes": {},
           "pending": [{"plugin": "jira", "tool": "jira_transition_issue", "title": "Move issue", "destructive": False,
                        "args": {"comment": "Closing as done.\nSecond line.", "transition_id": "31", "issue_key": "ABC-1"}}],
           "messages": [{"role": "user", "content": "close ABC-1"},
                        {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "jira__jira_get_transitions", "input": {}}]},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "ok"}]},
                        {"role": "assistant", "content": [{"type": "tool_use", "id": "b", "name": "jira__jira_transition_issue", "input": {}}]}]},
    "s5": {"id": "s5", "title": "Delete XYZ-9", "provider": "circuit", "updated_at": "2026-10-11T06:00:00", "routes": {},
           "pending": [{"plugin": "jira-bridge", "tool": "jira_delete_issue", "title": "Delete issue", "destructive": True, "args": {"issue_key": "XYZ-9"}},
                       {"plugin": "jira-bridge", "tool": "jira_add_comment", "title": "Add comment", "destructive": False, "args": {"issue_key": "ABC-2", "body": "<b>hi</b> `x`"}}],
           "messages": [{"role": "user", "content": "delete XYZ-9 and comment on ABC-2"},
                        {"role": "assistant", "content": [{"type": "tool_use", "id": "b", "name": "jira-bridge__jira_delete_issue", "input": {}}]}]},
    "s4": {"id": "s4", "title": "Find spaces", "provider": "circuit", "updated_at": "2026-10-11T07:00:00", "pending": None, "routes": {},
           "messages": [{"role": "user", "content": "list spaces"},
                        {"role": "assistant", "content": [{"type": "tool_use", "id": "a", "name": "webex__webex-search-spaces", "input": {}},
                                                          {"type": "tool_use", "id": "b", "name": "webex__webex-search-spaces", "input": {}}]},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "ok"}]},
                        {"role": "assistant", "content": [{"type": "text", "text": "Found 3 spaces."}]}]},
})
log = st.session_state.setdefault("calls", [])
if "providers" in st.session_state:
    PROVIDERS = st.session_state["providers"]


ATT = [{"id": "i1", "source": "jira-bridge", "kind": "due", "title": "ABC-1 Fix login", "detail": "Overdue since 2026-10-09", "why": "",
        "priority": 90, "status": "new", "meta": {"issue_key": "ABC-1"}, "first_seen": "2026-10-10T08:00:00Z", "last_seen": "2026-10-11T08:00:00Z"}]
st.session_state.setdefault("user", {"role": "admin", "display_name": "Maha Nanda"})


def fake_get(path, **p):
    log.append(("GET", path))
    if path.startswith("/api/attention") and st.session_state.get("att_forbidden"):
        raise api.ApiError(403, "admin role required")
    if path == "/api/attention/status":
        return {"enabled": True, "interval_minutes": 15, "open": len(ATT), "new": len(ATT), "summary": {}, "last_finished": "2026-10-11T08:00:00Z", "ok": True}
    if path == "/api/attention":
        return ATT
    if path == "/api/chat/providers":
        return PROVIDERS
    if path == "/api/chat/sessions":
        return sorted(({k: v for k, v in s.items() if k not in ("messages", "pending")} for s in db.values()),
                      key=lambda s: s["updated_at"], reverse=True)
    m = re.match(r"/api/chat/sessions/(\w+)$", path)
    if m:
        return db[m[1]]
    raise AssertionError(path)


def fake_post(path, json=None, **kw):
    log.append(("POST", path, json))
    if path == "/api/chat/sessions":
        sid = f"n{len(db) + 1}"
        db[sid] = {"id": sid, "title": "New chat", "provider": json.get("provider") or "", "updated_at": "2026-10-11T09:00:00",
                   "pending": None, "routes": {}, "messages": []}
        return db[sid]
    m = re.match(r"/api/chat/sessions/(\w+)/send$", path)
    s = db[m[1]]
    if st.session_state.get("fail_send"):
        raise api.ApiError(502, "the provider answered 500: boom")
    if json.get("approve") is not None:
        s["pending"] = None
        s["messages"].append({"role": "assistant", "content": [{"type": "text", "text": "Done." if json["approve"] else "Cancelled."}]})
    if json.get("message") is not None:
        if s["title"] == "New chat":
            s["title"] = json["message"][:60]
        s["messages"] += [{"role": "user", "content": json["message"]},
                          {"role": "assistant", "content": [{"type": "text", "text": f"echo: {json['message']}"}]}]
    if json.get("provider"):
        s["provider"] = json["provider"]
    s["updated_at"] = "2026-10-11T10:00:00"
    return s


def fake_delete(path):
    log.append(("DELETE", path))
    db.pop(path.rsplit("/", 1)[1])


events = st.session_state.setdefault("events", [])
_orig_chat_message, _orig_spinner = st.chat_message, st.spinner


def logged_chat_message(name, *a, **k):
    events.append(f"bubble:{name}")
    return _orig_chat_message(name, *a, **k)


def logged_spinner(text="", *a, **k):
    events.append(f"spinner:{text}")
    return _orig_spinner(text, *a, **k)


st.chat_message, st.spinner = logged_chat_message, logged_spinner
_post = fake_post


def ordered_post(path, json=None, **kw):
    events.append(f"post:{path}")
    return _post(path, json, **kw)


fake_post = ordered_post
api.get, api.post, api.delete = fake_get, fake_post, fake_delete
chat._now = lambda: datetime(2026, 10, 11, 12, 0)
chat.render()
