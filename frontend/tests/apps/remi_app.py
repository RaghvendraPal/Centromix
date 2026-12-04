"""Test harness: Remi's server side with the browser component and the backend replaced by fakes."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from views import remi

st.session_state.setdefault("user", {"role": "user", "email": "ann.lee@x.com", "display_name": "Mahesh Anan"})
st.session_state.setdefault("access_token", "t")
calls = st.session_state.setdefault("calls", [])
switched = st.session_state.setdefault("switched", [])


def fake_component(**kw):
    st.session_state["component_args"] = kw
    return st.session_state.get("component_value")


remi._component = fake_component


def public_get(path):
    calls.append(("PUBLIC", path))
    if st.session_state.get("config_fail"):
        raise api.ApiError(500, "down")
    return {"remi_enabled": st.session_state.get("remi_on", True)}


def get(path, **p):
    calls.append(("GET", path))
    return [{"id": "circuit", "label": "Circuit"}]


def post(path, body=None, **kw):
    calls.append(("POST", path, body))
    err = st.session_state.get("send_error")
    if err and path.endswith("/send"):
        raise api.ApiError(*err)
    if path == "/api/chat/sessions":
        return {"id": "s-new"}
    if st.session_state.get("pending"):
        return {"messages": [], "pending": [{"plugin": "jira", "tool": "jira_transition_issue", "title": "Move issue ABC-1 to Done"}]}
    return {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": [{"type": "text", "text": st.session_state.get("answer", "You have three things.")}]}], "pending": None}


api.public_get, api.get, api.post = public_get, get, post
st.switch_page = lambda page: switched.append(page)
remi.widget("CHAT-PAGE")
