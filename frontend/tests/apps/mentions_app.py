"""Test harness page: the real Webex Mentions page with the backend replaced by an in-memory fake."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from integrations.webex import pages

G = lambda sid, title, msgs: {"space": {"id": sid, "title": title, "type": "group", "lastActivity": "2026-10-10T10:00:00.000Z"}, "messages": msgs}  # noqa: E731
M = lambda i, who, text, at: {"id": i, "personEmail": who, "text": text, "created": at}  # noqa: E731
GROUPS = [G("S1", "Team Alpha", [M("m1", "ann@x.com", "older: please check", "2026-10-10T08:00:00.000Z"), M("m2", "bo@x.com", "newer: <b>urgent</b> **now**", "2026-10-10T10:00:00.000Z")]),
          G("S2", "Release threads", [M("m3", "cy@x.com", "one mention", "2026-10-09T10:00:00.000Z")]),
          G("S3", "Quiet", [M("m4", "di@x.com", "x", "2026-10-08T10:00:00.000Z")]), G("S4", "Fourth", [M("m5", "ed@x.com", "y", "2026-10-07T10:00:00.000Z")])]
log = st.session_state.setdefault("calls", [])


def fake_get_page(path, **params):
    log.append(("PAGE", path, dict(params)))
    if st.session_state.get("fail"):
        raise api.ApiError(*st.session_state["fail"])
    data = st.session_state.get("groups", GROUPS)
    return data, {"x-checked-spaces": str(st.session_state.get("checked", 12)), "x-failed-spaces": str(st.session_state.get("failed", 0))}


api.get_page = fake_get_page
pages.mentions()
