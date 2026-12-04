import html
from datetime import datetime

import streamlit as st

from core import api_client as api
from core import notify
from core import session
from views import profile_menu

STYLE = """<style>
.pf-card{display:flex;gap:1.1rem;align-items:center;border:1px solid #D5DEEA;border-radius:10px;background:#fff;padding:1.1rem 1.3rem;margin-bottom:1rem;box-shadow:0 1px 3px rgba(20,35,58,.07)}
.pf-av{width:64px;height:64px;border-radius:50%;background:linear-gradient(135deg,#049FD9,#0B5FD6);color:#fff;font-size:1.4rem;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.pf-name{font-size:1.25rem;font-weight:700;color:#14233A}.pf-mail{color:#5B6B7F;font-size:.9rem}
.pf-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem 1.5rem;margin-top:.7rem}
.pf-fl{display:block;font-size:.66rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#7B8AA0}.pf-fv{display:block;font-size:.88rem;color:#1F2D3D}
.pf-role{display:inline-block;padding:0 .55rem;border-radius:999px;background:#E3EEFB;color:#0B3D91;font-size:.72rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em}
</style>"""


def when(iso: str | None) -> str:
    try:
        return datetime.fromisoformat((iso or "").rstrip("Z")).strftime("%d %b %Y, %H:%M UTC")
    except ValueError:
        return "never"


def render():
    st.markdown(STYLE, unsafe_allow_html=True)
    u = session.user()
    st.title("My profile")
    e = html.escape
    fact = lambda label, value: f'<div><span class="pf-fl">{label}</span><span class="pf-fv">{value}</span></div>'  # noqa: E731
    st.markdown(
        f'<div class="pf-card"><div class="pf-av">{e(profile_menu.initials(u))}</div><div style="flex:1"><div class="pf-name">{e(u.get("display_name") or u.get("email") or "")}</div>'
        f'<div class="pf-mail">{e(u.get("email") or "")}</div><div class="pf-facts">'
        + fact("Role", f'<span class="pf-role">{e(u.get("role") or "")}</span>')
        + fact("Sign-in", e(u.get("auth_provider") or "local"))
        + fact("Member since", e(when(u.get("created_at"))))
        + fact("Last sign-in", e(when(u.get("last_login_at")))) + "</div></div></div>", unsafe_allow_html=True)

    st.subheader("Name")
    with st.form("profile_name"):
        name = st.text_input("Display name", u.get("display_name") or "", max_chars=80)
        if st.form_submit_button("Save name"):
            try:
                st.session_state.user = api.patch("/api/auth/me", {"display_name": name})
                notify.success("Name saved", rerun=True)
            except api.ApiError as err:
                st.error(err.detail if isinstance(err.detail, str) else "Check the name")

    st.subheader("Appearance")
    current = next(k for k, v in profile_menu.APPEARANCE.items() if v == profile_menu.mode(u))
    choice = st.segmented_control("Theme", list(profile_menu.APPEARANCE), default=current, key="account_theme", selection_mode="single",
                                  help="System follows your computer's light or dark setting. Dark is an approximation and may look slightly different on some pages.")
    if choice and choice != current:
        profile_menu._save_theme(choice)
        st.rerun()

    st.subheader("Change password")
    with st.form("pw"):
        cur = st.text_input("Current password", type="password")
        new = st.text_input("New password (min 10 characters)", type="password")
        if st.form_submit_button("Change password"):
            try:
                api.post("/api/auth/change-password", {"current_password": cur, "new_password": new})
                api.clear_auth()
                notify.success("Password changed. All sessions were signed out; please sign in again.", rerun=True)
            except api.ApiError as err:
                st.error(err.detail if isinstance(err.detail, str) else "Invalid input")

    st.subheader("Session")
    if st.button("Sign out", icon=":material/logout:", key="account_signout"):
        session.sign_out()
