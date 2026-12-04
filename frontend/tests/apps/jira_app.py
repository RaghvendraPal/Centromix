"""Test harness page: the real Jira Issues page with the backend replaced by an in-memory fake that behaves like the API."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from integrations.jira import pages

P = lambda n, e: {"name": n, "email": e}  # noqa: E731
BASE = {"url": "https://jira.example/browse/", "status_category": "", "issue_type": "Story", "labels": [], "created": "2026-10-01T08:00:00.000+0000"}
ISSUES = [
    {**BASE, "key": "ABC-1", "summary": "Fix login redirect", "url": "https://jira.example/browse/ABC-1", "status": "In Progress", "priority": "High", "issue_type": "Bug",
     "assignee": P("Alex", "alex@x.com"), "reporter": P("Bo", "bo@x.com"), "due": "2026-10-09", "updated": "2026-10-10T10:00:00.000+0000", "labels": ["auth"],
     "description": "Users bounce back.\nSecond line **not bold** <b>x</b>", "acceptance_criteria": "* redirects to dashboard", "scrum_team": "Phoenix",
     "comments": [{"id": "c2", "author": "Alex", "created": "2026-10-10T09:00:00.000+0000", "body": "Found the cause"},
                  {"id": "c1", "author": "Bo", "created": "2026-10-09T09:00:00.000+0000", "body": "Looking into it"}], "comment_count": 2},
    {**BASE, "key": "ABC-2", "summary": "<script>alert(1)</script> Add audit log", "url": "https://jira.example/browse/ABC-2", "status": "To Do", "priority": "Medium",
     "assignee": None, "reporter": None, "due": "", "updated": "2026-10-08T10:00:00.000+0000", "description": "x" * 1500, "acceptance_criteria": "", "scrum_team": "",
     "comments": [], "comment_count": 0},
]
st.session_state.setdefault("issues_db", [dict(i) for i in ISSUES])
log = st.session_state.setdefault("calls", [])


def fake_get(path, **p):
    log.append(("GET", path, dict(p)))
    fail = st.session_state.get("fail")
    if fail:
        raise api.ApiError(*fail)
    token = p.get("page_token", "")
    items = st.session_state["issues_db"]
    paged = st.session_state.get("paged", True)  # True: the first page holds one issue, "Load more" brings the rest
    page = items if not paged else (items[:1] if not token else items[1:])
    return {"issues": page, "next_page_token": "tok" if paged and not token and len(items) > 1 else "",
            "total": st.session_state.get("total", len(items)), "jql": "x"}


def fake_post(path, json=None, **kw):
    log.append(("POST", path, json))
    key = path.split("/")[4]
    if st.session_state.get("fail_post"):
        raise api.ApiError(502, "Jira said: boom")
    issue = next(i for i in st.session_state["issues_db"] if i["key"] == key)
    issue["comments"] = [{"id": "new", "author": "Alex", "created": "2026-10-11T08:00:00.000+0000", "body": json["body"]}, *issue["comments"]]
    issue["comment_count"] = len(issue["comments"])
    return {"ok": True, "issue": issue}


api.get, api.post = fake_get, fake_post
pages.issues()
