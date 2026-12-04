"""Test harness page: the real GitHub pages with the backend replaced by an in-memory fake. session_state["page"] picks the page."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from integrations.github import PAGES

REPOS = {"login": "me", "count": 3, "truncated": False, "repositories": [
    {"name": "org/alpha", "private": True, "role": "admin", "fork": False, "archived": False, "pushed_at": "2026-10-10T08:00:00Z", "url": "https://gh.example/org/alpha", "description": "<b>Core</b> service"},
    {"name": "org/beta", "private": False, "role": "write", "fork": True, "archived": False, "pushed_at": "2026-10-09T08:00:00Z", "url": "https://gh.example/org/beta", "description": ""},
    {"name": "bob/gamma", "private": False, "role": "read", "fork": False, "archived": False, "pushed_at": None, "url": "javascript:alert(1)", "description": ""}]}
PR = lambda n, title, state="open", draft=False, roles=("authored",): {"repo": "org/alpha", "number": n, "title": title, "author": "me", "state": state, "draft": draft,  # noqa: E731
                                                                      "updated_at": "2026-10-11T08:00:00Z", "created_at": "2026-10-01T08:00:00Z", "conversation_comments": 2,
                                                                      "url": f"https://gh.example/org/alpha/pull/{n}", "my_role": list(roles)}
FB = lambda by, text, **kw: {"kind": "inline", "by": by, "at": "2026-10-11T09:00:00Z", "file": "x.py", "line": 7, "reply": False, "text": text, "url": "https://gh.example/c", **kw}  # noqa: E731
log = st.session_state.setdefault("calls", [])


CONV = {"viewer": "me", "pr": {"repo": "org/alpha", "number": 2, "id": "PR1", "title": "Fix <i>login</i>", "body": "<!-- template note -->\n\n## Summary\n\nFixes the redirect.\n\n- first point\n- second point\n  - nested point\n\n### Checklist\n\n- [x] Tests added\n- [ ] Docs updated\n\n| File | Change |\n|------|--------|\n| `x.py` | retry added |\n| `y.py` | typo fixed |\n\n![screenshot](https://private.example/img.png)", "url": "https://gh.example/org/alpha/pull/2",
        "author": "me", "state": "open", "draft": False, "base": "main", "head": "fix/login", "additions": 12, "deletions": 3, "files": 2, "review_decision": "changes_requested",
        "created_at": "2026-10-01T08:00:00Z", "updated_at": "2026-10-11T09:00:00Z", "labels": ["backend"], "requested_reviewers": ["cy"]},
        "counts": {"threads": 2, "unresolved": 1, "needs_reply": 1},
        "timeline": [
            {"kind": "comment", "id": "C1", "by": "bob", "at": "2026-10-02T08:00:00Z", "text": "Please add <b>tests</b>", "url": "u"},
            {"kind": "review", "id": "R1", "by": "bob", "at": "2026-10-03T08:00:00Z", "state": "CHANGES_REQUESTED", "text": "Needs work", "url": "u"},
            {"kind": "thread", "id": "T1", "path": "x.py", "line": 7, "outdated": False, "resolved": False, "resolved_by": "", "diff": "@@ -1 +1 @@\n-old\n+new", "needs_reply": True,
             "at": "2026-10-03T08:02:00Z", "last_at": "2026-10-03T08:02:00Z", "comments": [{"id": "K1", "by": "bob", "at": "2026-10-03T08:02:00Z", "text": "rename this:\n\n1. first\n2. second\n\n- [ ] done?", "url": "k"}]},
            {"kind": "thread", "id": "T2", "path": "old.py", "line": 1, "outdated": False, "resolved": True, "resolved_by": "me", "diff": "", "needs_reply": False,
             "at": "2026-10-04T08:00:00Z", "last_at": "2026-10-04T08:00:00Z", "comments": [{"id": "K2", "by": "ann", "at": "2026-10-04T08:00:00Z", "text": "typo", "url": "k"}]}]}
posts = st.session_state.setdefault("posts", [])


def fake_post(path, json=None, **kw):
    posts.append((path, json))
    if st.session_state.get("fail_post"):
        raise api.ApiError(502, "GitHub refused: the token needs write access")
    return {"ok": True}


def fake_get(path, **p):
    log.append((path, dict(p)))
    if path == "/api/github/pull":
        return CONV
    if st.session_state.get("fail"):
        raise api.ApiError(409, "No connected GitHub integration with the hub's GitHub tools was found.")
    if path == "/api/github/repositories":
        return REPOS
    if path == "/api/github/pulls":
        return {"login": "me", "relation": p["relation"], "state": p["state"], "count": 2, "pull_requests": [PR(2, "Fix <i>login</i>", draft=True, roles=("authored", "reviewed")), PR(1, "Add retry", "merged")]}
    return {"login": "me", "scope": p["scope"], "state": p["state"], "days": p["days"], "pull_requests_checked": 3, "pull_requests_with_feedback": 1, "could_not_read": 0,
            "results": [{"repo": "org/alpha", "number": 2, "title": "Fix login", "author": "me", "state": "open", "url": "https://gh.example/org/alpha/pull/2",
                         "counts": {"reviews": 1, "inline": 1, "comments": 0},
                         "action": {"required": p["scope"] == "on_my_prs", "people": ["bob", "ann"], "reasons": ["Changes requested by ann"], "blocking_reviewers": ["ann"]} if p["scope"] == "on_my_prs" else None,
                         "feedback": [FB("bob", "please <b>rename</b> this"), {"kind": "review", "by": "ann", "at": "2026-10-10T09:00:00Z", "state": "CHANGES_REQUESTED", "text": "needs tests", "url": "https://gh.example/r"}]}],
            "note": "Whether a conversation is resolved is not available here."}


api.get, api.post = fake_get, fake_post
PAGES[st.session_state.get("page", "github_repos")](st.session_state.get("pid", "github-hub"))
