"""Browser session: access token in session_state, refresh token in a cookie so reloads stay signed in.

The cookie is set from JavaScript (Streamlit limitation), so it cannot be HttpOnly. It is SameSite=Strict
and only holds the revocable refresh token. For SSO, switch to Streamlit's native OIDC (`st.login`).
"""
import os
import time
from datetime import datetime, timedelta, timezone

import streamlit as st
from streamlit_cookies_controller.cookie_controller import _cookie_controller  # pinned: ==0.0.4

from core import api_client as api

COOKIE = "hub_rt"


def _opts(max_age: int | None = None) -> dict:
    # the component's JS requires `expires` (an ISO date) or it throws "option expires is invalid"
    expires = datetime.now(timezone.utc) + timedelta(seconds=max_age or 0)
    return {"path": "/", "sameSite": "strict", "expires": expires.isoformat(),
            "secure": os.getenv("PUBLIC_URL", "").startswith("https"),  # never sent over plain http
            **({"maxAge": max_age} if max_age else {})}


# The cookie component must be mounted for the browser to run its JS. It is mounted only for the run
# right after sign-in/out (queued in session_state, see flush_cookie) because keeping it mounted on
# every run makes its reruns render the page twice under st.navigation.
def flush_cookie() -> None:
    """Call once per run, inside a container. Delivers a queued cookie set/remove to the browser."""
    op = st.session_state.get("cookie_op")
    if not op:
        return
    if op.get("delivered"):  # it had one full run mounted; unmount now
        st.session_state.pop("cookie_op")
        return
    if op["action"] == "set":
        _cookie_controller(method="set", name=COOKIE, value=op["value"], options=_opts(op["max_age"]), nonce=op["nonce"])
    else:
        _cookie_controller(method="remove", name=COOKIE, options=_opts(), nonce=op["nonce"])
    op["delivered"] = True


def restore() -> None:
    """Re-establish the session after a page reload from the refresh-token cookie."""
    if st.session_state.get("access_token"):
        return
    rt = st.context.cookies.get(COOKIE)
    if not rt:
        return
    st.session_state.refresh_token = rt
    if not api._refresh():  # noqa: SLF001
        api.clear_auth()


def is_authed() -> bool:
    return bool(st.session_state.get("access_token") and st.session_state.get("user"))


def user() -> dict:
    return st.session_state.get("user") or {}


def is_admin() -> bool:
    return user().get("role") == "admin"


def sign_in(tokens: dict) -> None:
    st.session_state.access_token = tokens["access_token"]
    st.session_state.refresh_token = tokens["refresh_token"]
    st.session_state.user = tokens["user"]
    st.session_state.warn_seconds = tokens.get("session_warning_seconds", 300)
    st.session_state.pop("warned_for", None)
    st.session_state.cookie_op = {"action": "set", "value": tokens["refresh_token"], "nonce": time.time(),
                                  "max_age": tokens.get("refresh_expires_in", 7 * 86400)}
    st.rerun()


def sign_out() -> None:
    rt = st.session_state.get("refresh_token")
    if rt:
        try:
            api.public_post("/api/auth/logout", {"refresh_token": rt})
        except api.ApiError:
            pass
    api.clear_auth()
    st.session_state.pop("msgs", None)
    st.session_state.pop("pending", None)
    st.session_state.cookie_op = {"action": "remove", "nonce": time.time()}
    st.rerun()


# ---- session expiry -------------------------------------------------------------
def seconds_left() -> float:
    """Seconds until the sign-in (refresh token) ends."""
    return api._exp(st.session_state.get("refresh_token", "")) - time.time()  # noqa: SLF001


def warn_seconds() -> int:
    if "warn_seconds" not in st.session_state:
        try:
            st.session_state.warn_seconds = api.public_get("/api/auth/config").get("session_warning_seconds", 300)
        except api.ApiError:
            st.session_state.warn_seconds = 300
    return st.session_state.warn_seconds


def extend() -> None:
    """"Stay signed in": get a fresh session for the same user."""
    tokens = api.public_post("/api/auth/extend", {"refresh_token": st.session_state.refresh_token})
    sign_in_quiet(tokens)


def sign_in_quiet(tokens: dict) -> None:
    """Like sign_in, but the caller decides when to rerun."""
    st.session_state.access_token = tokens["access_token"]
    st.session_state.refresh_token = tokens["refresh_token"]
    st.session_state.user = tokens["user"]
    st.session_state.warn_seconds = tokens.get("session_warning_seconds", 300)
    st.session_state.pop("warned_for", None)
    st.session_state.cookie_op = {"action": "set", "value": tokens["refresh_token"], "nonce": time.time(),
                                  "max_age": tokens.get("refresh_expires_in", 8 * 3600)}


def expire() -> None:
    """The session ran out: sign out locally and tell the login page why."""
    api.clear_auth()
    st.session_state.pop("msgs", None)
    st.session_state.pop("pending", None)
    st.session_state.session_expired = True
    st.session_state.cookie_op = {"action": "remove", "nonce": time.time()}
    st.rerun(scope="app")
