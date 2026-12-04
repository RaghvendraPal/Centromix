"""Test harness page: the real Webex Spaces page with the backend replaced by an in-memory fake that behaves like the
real API (newest page first, `before` cursor, `limit`, `fresh`)."""
import re
import sys
from datetime import datetime, timedelta

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from core import notify
from integrations.webex import pages

T0 = datetime(2026, 10, 10, 8, 0)
iso = lambda i: (T0 + timedelta(minutes=i)).isoformat(timespec="milliseconds") + "Z"  # noqa: E731
SPACES = [
    {"id": "alpha", "title": "Team Alpha", "type": "group", "lastActivity": iso(500)},
    {"id": "anna", "title": "Anna Smith", "type": "direct", "lastActivity": iso(400)},
    {"id": "busy", "title": "Busy room", "type": "group", "lastActivity": iso(300)},
    {"id": "empty", "title": "Quiet room", "type": "group", "lastActivity": iso(100)},
] + [{"id": f"s{i}", "title": f"Space {i:03d}", "type": "group", "lastActivity": iso(99 - i)} for i in range(1, 117)]  # 120 in total
MSGS = {
    "busy": [{"id": f"m{i}", "roomId": "busy", "personEmail": "p@x.com", "text": f"msg {i}", "created": iso(i)} for i in range(1, 61)],
    "alpha": [{"id": "h1", "roomId": "alpha", "personEmail": "e@x.com", "text": "", "created": iso(1)}],  # e.g. a file only
    "thr": [{"id": "t1", "roomId": "thr", "personEmail": "a@x.com", "text": "release plan?", "created": iso(1)},
            {"id": "t2", "roomId": "thr", "personEmail": "b@x.com", "text": "draft ready", "created": iso(2), "parentId": "t1"},
            {"id": "t3", "roomId": "thr", "personEmail": "c@x.com", "text": "unrelated", "created": iso(3)},
            {"id": "t4", "roomId": "thr", "personEmail": "a@x.com", "text": "thanks", "created": iso(4), "parentId": "t1"},
            {"id": "t5", "roomId": "thr", "personEmail": "d@x.com", "text": "late answer", "created": iso(5), "parentId": "old"}],
    "evil": [{"id": "e1", "roomId": "evil", "personEmail": "[a](http://evil)@x.com", "created": iso(1),
              "text": "[click](http://evil.example) **bold** ![img](http://e/i.png) :material/delete: <script>x</script>\nsecond line"}],
}
log = st.session_state.setdefault("calls", [])


def fake_get(path, **params):
    log.append(("GET", path, dict(params)))
    if st.session_state.get("fail409"):
        raise api.ApiError(409, "Webex plugin is not connected (needs_auth)")
    m = re.match(r"/api/webex/spaces/(\w+)/threads/(\w+)$", path)
    if m:
        every = MSGS[m[1]]
        parent = next((x for x in every if x["id"] == m[2]), {"id": m[2], "roomId": m[1], "personEmail": "old@x.com", "text": "an old message", "created": iso(0)})
        return {"parent": parent, "replies": [x for x in every if x.get("parentId") == m[2]], "truncated": False}
    m = re.match(r"/api/webex/spaces/(\w+)/messages$", path)
    if m:
        msgs = sorted(MSGS.get(m[1], []), key=lambda x: x["created"], reverse=True)  # server: newest first
        if params.get("before"):
            msgs = [x for x in msgs if x["created"] < params["before"]]
        return sorted(msgs[: int(params["limit"])], key=lambda x: x["created"])  # API: oldest first within the page
    raise AssertionError(f"unexpected call {path}")


def fake_get_page(path, **params):
    """GET /api/webex/spaces with limit/offset: the page plus the X-Total-Count header."""
    log.append(("PAGE", path, dict(params)))
    if st.session_state.get("fail409"):
        raise api.ApiError(409, "Webex plugin is not connected (needs_auth)")
    q = params.get("q", "").lower()
    items = sorted((s for s in SPACES if q in s["title"].lower()), key=lambda s: s["lastActivity"], reverse=True)
    off, lim = int(params.get("offset", 0)), int(params["limit"])
    return items[off: off + lim], {"x-total-count": str(len(items))}


def fake_post(path, json=None, **kw):
    log.append(("POST", path, json))
    return {"ok": True}


api.get, api.get_page, api.post = fake_get, fake_get_page, fake_post
notify.show()
pages.spaces()
