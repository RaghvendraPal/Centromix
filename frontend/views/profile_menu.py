"""The profile menu in the top right corner: who is signed in, a link to My profile, the appearance (light, dark or follow the
system) and Sign out."""
import html
import re

import streamlit as st

from core import api_client as api
from core import session, theme

APPEARANCE = {"Light": "light", "Dark": "dark", "System": "system"}

STYLE = """<style>
.st-key-profile_menu{position:fixed;top:.55rem;right:3.9rem;z-index:1000002;width:auto !important}
.st-key-profile_menu [data-testid="stPopover"] button{width:2.4rem;height:2.4rem;min-height:0;padding:0;border-radius:50% !important;
  background:linear-gradient(135deg,#049FD9,#0B5FD6) !important;border:2px solid #fff !important;box-shadow:0 1px 4px rgba(13,39,77,.35)}
.st-key-profile_menu [data-testid="stPopover"] button p{color:#fff !important;font-size:.8rem;font-weight:700;letter-spacing:.02em}
.st-key-profile_menu [data-testid="stPopover"] button [data-testid="stIconMaterial"],.st-key-profile_menu [data-testid="stPopover"] button svg{display:none}
.st-key-profile_menu [data-testid="stPopoverButton"] > div > div[aria-hidden="true"]{display:none !important}
.st-key-profile_menu [data-testid="stPopoverButton"] > div{margin:0 !important;width:100%;gap:0;justify-content:center}
.pm-head{display:flex;gap:.7rem;align-items:center;padding:.1rem 0 .6rem}
.pm-av{width:42px;height:42px;border-radius:50%;background:linear-gradient(135deg,#049FD9,#0B5FD6);color:#fff;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.pm-name{font-weight:700;font-size:.95rem;line-height:1.2}.pm-mail{font-size:.8rem;color:#6B7B90;word-break:break-all}
.pm-role{display:inline-block;margin-top:.2rem;padding:0 .5rem;border-radius:999px;background:#E3EEFB;color:#0B3D91;font-size:.7rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em}
</style>"""


def initials(user: dict) -> str:
    words = re.findall(r"[A-Za-z0-9]+", user.get("display_name") or (user.get("email") or "?").split("@")[0])
    if not words:
        return "?"
    first = words[0][0] + (words[-1][0] if len(words) > 1 else words[0][1:2])
    return first.upper()


def mode(user: dict | None = None) -> str:
    """The saved appearance of the signed-in user: light (default), dark or system."""
    m = ((user or session.user()).get("preferences") or {}).get("theme")
    return m if m in APPEARANCE.values() else "light"


def _save_theme(choice: str | None) -> None:
    if not choice or APPEARANCE[choice] == mode():
        return
    try:
        st.session_state.user = api.patch("/api/auth/me", {"preferences": {"theme": APPEARANCE[choice]}})
    except api.ApiError as e:
        st.session_state["profile_error"] = e.detail if isinstance(e.detail, str) else "Could not save the appearance"


def render(pages: dict | None = None) -> None:
    """Draw the avatar and its menu. `pages` maps page keys to st.Page objects (for the My profile link)."""
    u = session.user()
    st.markdown(STYLE, unsafe_allow_html=True)
    name = u.get("display_name") or u.get("email") or ""
    with st.container(key="profile_menu"):
        with st.popover(initials(u), help="Profile", use_container_width=False):
            st.markdown(f'<div class="pm-head"><div class="pm-av">{html.escape(initials(u))}</div><div><div class="pm-name">{html.escape(name)}</div>'
                        f'<div class="pm-mail">{html.escape(u.get("email") or "")}</div><span class="pm-role">{html.escape(u.get("role") or "")}</span></div></div>',
                        unsafe_allow_html=True)
            if pages and pages.get("account"):
                st.page_link(pages["account"], label="My profile", icon=":material/person:", use_container_width=True)
            current = next(k for k, v in APPEARANCE.items() if v == mode())
            choice = st.segmented_control("Appearance", list(APPEARANCE), default=current, key="profile_theme", selection_mode="single")
            if choice and choice != current:
                _save_theme(choice)
                st.rerun()
            if err := st.session_state.pop("profile_error", None):
                st.error(err)
            st.divider()
            if st.button("Sign out", icon=":material/logout:", use_container_width=True, key="menu_signout"):
                session.sign_out()


def apply_appearance() -> None:
    theme.appearance(mode())
