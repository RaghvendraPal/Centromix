"""Test harness: the profile menu and My profile page with the backend replaced by a small fake."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from views import account, footer, profile_menu

MOCK_USERS = {
    "u1": {"id": "u1", "email": "ashutosh3@capgemini.com", "display_name": "Ashutosh Das", "role": "admin", "auth_provider": "local",
           "created_at": "2026-10-01T08:00:00", "last_login_at": "2026-10-11T09:30:00", "preferences": {}},
    "u2": {"id": "u2", "email": "", "display_name": "Deepika Goswami", "role": "user", "auth_provider": "local",
           "created_at": "2026-10-02T08:00:00", "last_login_at": None, "preferences": {}},
    "u3": {"id": "u3", "email": "raghvendra.pal@capgemini.com", "display_name": "Raghvendra Pal", "role": "user", "auth_provider": "local",
           "created_at": "2026-10-03T08:00:00", "last_login_at": None, "preferences": {}},
}

st.session_state.setdefault("user", dict(MOCK_USERS["u1"]))
st.session_state.setdefault("mock_user_id", st.session_state.user["id"])
st.selectbox(
    "Test user",
    options=list(MOCK_USERS),
    format_func=lambda user_id: f'{MOCK_USERS[user_id]["display_name"]} ({user_id})',
    key="mock_user_id",
)
if st.session_state.user["id"] != st.session_state.mock_user_id:
    st.session_state.user = dict(MOCK_USERS[st.session_state.mock_user_id])
st.session_state.setdefault("access_token", "t")
calls = st.session_state.setdefault("calls", [])
signed_out = st.session_state.setdefault("signed_out", [])


def fake_patch(path, json=None):
    calls.append((path, json))
    u = dict(st.session_state["user"])
    if "display_name" in json:
        u["display_name"] = json["display_name"]
    if "preferences" in json:
        u["preferences"] = {**u["preferences"], **json["preferences"]}
    return u


api.patch = fake_patch
from core import session  # noqa: E402

session.sign_out = lambda: signed_out.append(True)
profile_menu.apply_appearance()
profile_menu.render(None)
with st.sidebar:
    footer.render()
if st.session_state.get("page") == "profile":
    account.render()
