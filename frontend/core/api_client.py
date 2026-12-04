import base64
import json
import os
import time

import httpx
import streamlit as st

BASE = os.getenv("API_BASE_URL", "http://localhost:8000")
AUTH_KEYS = ("access_token", "refresh_token", "user")


class ApiError(Exception):
    def __init__(self, status: int, detail):
        self.status, self.detail = status, detail
        super().__init__(f"{status}: {detail}")


def _exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except Exception:  # noqa: BLE001
        return 0.0


def clear_auth() -> None:
    for k in AUTH_KEYS:
        st.session_state.pop(k, None)


def _refresh() -> bool:
    """Get a new access token with the refresh token. On failure the user is signed out."""
    rt = st.session_state.get("refresh_token")
    if not rt:
        return False
    try:
        r = httpx.post(f"{BASE}/api/auth/refresh", json={"refresh_token": rt}, timeout=15)
    except httpx.HTTPError:
        return False
    if r.status_code != 200:
        clear_auth()
        return False
    d = r.json()
    st.session_state.access_token, st.session_state.user = d["access_token"], d["user"]
    return True


def _send(method: str, path: str, auth: bool, kw: dict) -> httpx.Response:
    headers = {}
    if auth and st.session_state.get("access_token"):
        if _exp(st.session_state.access_token) - time.time() < 30:
            _refresh()
        if st.session_state.get("access_token"):
            headers["Authorization"] = f"Bearer {st.session_state.access_token}"
    try:
        return httpx.request(method, f"{BASE}{path}", timeout=kw.pop("timeout", 90), headers=headers, **kw)
    except httpx.HTTPError as e:
        raise ApiError(0, f"backend unreachable at {BASE} ({e})") from e


def request(method: str, path: str, *, auth: bool = True, with_headers: bool = False, **kw):
    timeout = kw.get("timeout")
    r = _send(method, path, auth, dict(kw))
    if r.status_code == 401 and auth:
        if _refresh():
            r = _send(method, path, auth, dict(kw))
        if r.status_code == 401:  # session is really gone -> back to the login page
            clear_auth()
            st.rerun()
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        raise ApiError(r.status_code, detail)
    data = r.json() if r.content else None
    return (data, {k.lower(): v for k, v in r.headers.items()}) if with_headers else data


def get(path, **params): return request("GET", path, params=params)
def get_page(path, **params): return request("GET", path, params=params, with_headers=True)  # -> (data, headers)
def post(path, json=None, **kw): return request("POST", path, json=json, **kw)
def put(path, json=None): return request("PUT", path, json=json)
def patch(path, json=None): return request("PATCH", path, json=json)
def delete(path): return request("DELETE", path)
def public_get(path): return request("GET", path, auth=False)
def public_post(path, json=None): return request("POST", path, json=json, auth=False)
