"""Remi, the voice assistant: a floating microphone on every page that opens a panel, listens for "Hey Remi" (when the person switched
listening on), asks the AI Assistant, shows the answer and reads it aloud. The browser does the listening and speaking (components/remi);
this side sends the question to the same assistant and conversation as the AI Assistant screen and hands the answer back."""
import time
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from streamlit.errors import StreamlitAPIException

from core import api_client as api
from core import session

_component = None
ENABLED_TTL = 60  # seconds the on/off switch of the administrator is remembered per browser session
STYLE = """<style>
.st-key-remi{position:fixed;right:.7rem;bottom:.5rem;z-index:1000001;width:auto !important}
.st-key-remi iframe{border:0;background:transparent;color-scheme:normal}
</style>"""


def component():
    global _component
    if _component is None:
        _component = components.declare_component("remi", path=str(Path(__file__).resolve().parent.parent / "components" / "remi"))
    return _component


def enabled() -> bool:
    """The administrator's switch (Admin, General, "Remi voice assistant"), looked at most once a minute per session."""
    now = time.time()
    hit = st.session_state.get("_remi_on")
    if hit and now - hit[0] < ENABLED_TTL:
        return hit[1]
    try:
        on = bool(api.public_get("/api/auth/config").get("remi_enabled", True))
    except api.ApiError:
        on = hit[1] if hit else False
    st.session_state["_remi_on"] = (now, on)
    return on


def first_name(user: dict) -> str:
    name = (user.get("display_name") or "").strip()
    if name:
        return name.split()[0]
    local = ((user.get("email") or "").split("@")[0] or "").replace("_", ".").replace("-", ".").split(".")[0]
    return local.capitalize()


def last_reply(messages: list[dict]) -> str:
    """The text of the assistant's last answer in a conversation."""
    for m in reversed(messages or []):
        if m.get("role") != "assistant":
            continue
        c = m.get("content")
        text = c if isinstance(c, str) else "\n".join(b.get("text", "") for b in c or [] if isinstance(b, dict) and b.get("type") == "text")
        if text.strip():
            return text.strip()
    return ""


def _provider() -> str | None:
    pick = st.session_state.get("chat_provider_pref")
    if pick:
        return pick
    try:
        ps = api.get("/api/chat/providers")
    except api.ApiError:
        return None
    return ps[0]["id"] if ps else None


def ask(text: str) -> str:
    """Send a spoken or typed question to the assistant (the current conversation, or a new one) and return what to say back."""
    try:
        provider = _provider()
        sid = st.session_state.get("chat_sid")
        if not sid:
            sid = api.post("/api/chat/sessions", {"provider": provider})["id"]
            st.session_state["chat_sid"] = sid
        res = api.post(f"/api/chat/sessions/{sid}/send", {"message": text, "provider": provider, "voice": True}, timeout=300)
    except api.ApiError as e:
        detail = e.detail if isinstance(e.detail, str) else ""
        if "pending approval" in detail or "approval request first" in detail:
            return "There is an approval waiting in the AI Assistant. Please confirm or deny it there first."
        if e.status == 503 or "not configured" in detail:
            return "No language model is set up yet. An administrator can add one under Integrations, LLM."
        return f"Sorry, I could not do that. {detail[:160]}".strip()
    pending = res.get("pending") or []
    if pending:  # a change is never approved by voice: it needs a click
        what = "; ".join(p.get("title") or p.get("tool", "an action") for p in pending[:3])
        return f"I need your approval to {what}. Please confirm it on screen in the AI Assistant."
    return last_reply(res.get("messages") or []) or "I have nothing to say about that."


def _note(text: str) -> None:
    """Add a line Remi said to the current conversation (starting one if there is none), without asking the model anything."""
    if not text.strip():
        return
    try:
        sid = st.session_state.get("chat_sid")
        if not sid:
            sid = api.post("/api/chat/sessions", {"provider": _provider()})["id"]
            st.session_state["chat_sid"] = sid
        api.post(f"/api/chat/sessions/{sid}/note", {"text": text.strip()[:400]})
    except api.ApiError:
        pass  # the chat is a courtesy copy: voice keeps working without it


@st.fragment
def widget(chat_page=None) -> None:
    """Call once per page from the app shell. A fragment: speaking to Remi reruns only this part, not the page."""
    if not enabled():
        return
    u = session.user() or {}
    st.markdown(STYLE, unsafe_allow_html=True)
    with st.container(key="remi"):
        value = component()(name=first_name(u), speak=st.session_state.get("remi_speak"), lang="en-US", key="remi_c", default=None)
    if not value or value.get("id") == st.session_state.get("remi_seen"):
        return
    st.session_state["remi_seen"] = value["id"]
    if value.get("kind") == "say":  # Remi's own words (greeting, "any further commands?") belong to the conversation too
        _note(str(value.get("text") or ""))
        if st.session_state.get("_page") == "chat":
            st.rerun()
        return
    if value.get("kind") == "open_assistant":
        if chat_page:
            st.switch_page(chat_page)
        return
    if value.get("kind") != "command" or not str(value.get("text") or "").strip():
        return
    st.session_state["remi_speak"] = {"id": value["id"], "text": ask(str(value["text"]).strip())}
    if st.session_state.get("_page") == "chat":
        st.rerun()  # the AI Assistant screen shows the new messages
    if chat_page:
        st.switch_page(chat_page)  # one conversation: Remi's question and answer are shown in the AI Assistant chat, never in a window of their own
    try:
        st.rerun(scope="fragment")  # only Remi redraws, handing the answer to the browser
    except StreamlitAPIException:  # this run was a whole-page run, not a fragment run: redraw the page, which does the same
        st.rerun()

