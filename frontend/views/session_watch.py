"""Warns before the session ends and lets the user continue or sign out."""
import streamlit as st

from core import api_client as api
from core import session

TICK_SECONDS = 5


def _fmt(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


@st.dialog("Your session is about to expire")
def _dialog():
    st.write(f"You will be signed out in about **{_fmt(session.seconds_left())}**. Do you want to keep working?")
    c1, c2 = st.columns(2)
    if c1.button("Stay signed in", type="primary", use_container_width=True, key="dlg_stay"):
        _continue()
    if c2.button("Sign out", use_container_width=True, key="dlg_out"):
        session.sign_out()


def _continue():
    try:
        session.extend()
    except api.ApiError:
        session.expire()
    st.rerun(scope="app")


@st.fragment(run_every=TICK_SECONDS)
def watch():
    """Render inside the sidebar. Reruns every few seconds on its own, even if the user is idle."""
    left = session.seconds_left()
    if left <= 0:
        session.expire()
    if left > session.warn_seconds():
        return
    st.warning(f"Session ends in **{_fmt(left)}**")
    c1, c2 = st.columns(2)
    if c1.button("Stay signed in", type="primary", key="bn_stay"):
        _continue()
    if c2.button("Sign out", key="bn_out"):
        session.sign_out()
    rt = st.session_state.get("refresh_token")
    if st.session_state.get("warned_for") != rt:  # open the modal once per warning window
        st.session_state.warned_for = rt
        _dialog()
