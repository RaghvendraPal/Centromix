import html

import streamlit as st

from core import api_client as api
from core import session

from core.legal import APP_NAME, notice  # the same notice is shown at the foot of every page

# Full-screen cover: hides all Streamlit chrome, paints the whole viewport, brand panel + sign-in card.
CSS = """
<style>
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="stHeader"],
[data-testid="stToolbar"], [data-testid="stDecoration"], footer { display: none !important; }
html, body, [data-testid="stMain"], [data-testid="stAppViewContainer"] { scrollbar-gutter: stable; overflow-y: scroll; }
.stApp {
  background:
    radial-gradient(1000px 520px at 8% 0%, rgba(4,159,217,.28), transparent 62%),
    radial-gradient(800px 460px at 100% 100%, rgba(0,188,235,.18), transparent 60%),
    linear-gradient(160deg, #061429 0%, #0B2244 55%, #10305A 100%);
  min-height: 100vh;
}
.block-container { max-width: none; padding: 2rem 3rem 3rem !important; }
[data-testid="stHorizontalBlock"] { align-items: flex-start; }  /* panel stays put when the card height changes */
@media (min-width: 901px) { [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 4rem; } }
.hub-top { display:flex; align-items:center; justify-content:space-between; padding-bottom:1.1rem; margin-bottom:3rem;
  border-bottom:1px solid rgba(255,255,255,.12); }
.hub-logo { display:flex; align-items:center; gap:.75rem; color:#fff; font-size:1.15rem; font-weight:600; letter-spacing:.01em; }
.hub-mark { width:34px; height:34px; border-radius:9px; background:linear-gradient(135deg,#049FD9,#0B5FD6); display:flex; align-items:center; justify-content:center; }
.hub-top small { color:#8FA6C4; font-size:.8rem; letter-spacing:.14em; text-transform:uppercase; }
.hub-brand h1 { color:#fff; font-size:2.9rem !important; line-height:1.12; margin:.9rem 0 1rem; font-weight:650; letter-spacing:-.02em; border:0; padding:0; }
.hub-lead { color:#c9d6e6; font-size:1.2rem; line-height:1.6; max-width:46rem; margin:0; }
.hub-badge { display:inline-block; padding:.28rem .8rem; border-radius:999px; font-size:.78rem; font-weight:600;
  background: rgba(0,188,235,.14); color:#7fdcf5; letter-spacing:.12em; border:1px solid rgba(0,188,235,.38); }
.hub-sec { margin-top:2.4rem; }
.hub-sec h2 { color:#8FA6C4; font-size:.78rem !important; font-weight:700; letter-spacing:.16em; margin:0 0 .9rem; padding:0; border:0; text-transform:uppercase; }
.hub-grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(14.5rem,1fr)); gap:.9rem; }
.hub-card { background:rgba(255,255,255,.055); border:1px solid rgba(255,255,255,.12); border-radius:12px; padding:1rem 1.1rem; }
.hub-card:hover { background:rgba(255,255,255,.085); border-color:rgba(0,188,235,.45); }
.hub-ico { width:34px; height:34px; border-radius:8px; background:rgba(0,188,235,.15); display:flex; align-items:center; justify-content:center; margin-bottom:.65rem; }
.hub-card b { display:block; color:#fff; font-size:1rem; font-weight:600; margin-bottom:.25rem; }
.hub-card span { color:#b7c6da; font-size:.9rem; line-height:1.5; }
.hub-why { list-style:none; margin:0; padding:0; display:grid; grid-template-columns:repeat(auto-fit,minmax(14.5rem,1fr)); gap:.9rem; }
.hub-why li { color:#b7c6da; font-size:.92rem; line-height:1.5; padding:1rem 1.1rem 1rem 2.9rem; position:relative; background:rgba(255,255,255,.055); border:1px solid rgba(255,255,255,.12); border-radius:12px; }
.hub-why li:before { content:""; position:absolute; left:1.05rem; top:1.1rem; width:1rem; height:1rem; border-radius:50%;
  background:rgba(0,188,235,.2) url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'><path d='M4 8.4l2.6 2.6L12 5.6' fill='none' stroke='%237fdcf5' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'/></svg>") center/contain no-repeat; }
.hub-why b { color:#fff; font-weight:600; display:block; margin-bottom:.15rem; font-size:1rem; }
.hub-legal { flex:1; color:#7C91AE; text-align:center; }
.hub-trust { margin-top:2.6rem; padding-top:1.1rem; border-top:1px solid rgba(255,255,255,.12); color:#8FA6C4; font-size:.82rem; display:flex; gap:1.4rem; flex-wrap:wrap; }
[data-testid="stColumn"]:nth-child(2) > div { background:#fff; border-radius:14px; padding:2.2rem 2.2rem 1.6rem;
  box-shadow: 0 24px 60px rgba(0,0,0,.45); border-top: 4px solid #049FD9; min-height: 25rem; }
[data-testid="stColumn"]:nth-child(2) * { color:#111827; }
[data-testid="stColumn"]:nth-child(2) input { background:#f3f4f6 !important; color:#111827 !important; }
[data-testid="stColumn"]:nth-child(2) button[kind="primaryFormSubmit"], [data-testid="stColumn"]:nth-child(2) button[kind="primary"] { color:#fff; }
[data-testid="stColumn"]:nth-child(2) button[kind="primaryFormSubmit"] * { color:#fff; }
[data-testid="stForm"] { border: 0; padding: 0; }
.hub-welcome { color:#6B7280 !important; font-size:.92rem; margin:-.4rem 0 1rem; }
.hub-foot { color:#6B7280 !important; font-size:.78rem; text-align:center; margin-top:1rem; }
@media (max-width: 900px) { .hub-brand h1 { font-size:2.1rem !important; } .hub-lead { font-size:1.05rem; } [data-testid="stHorizontalBlock"] { gap: 1.5rem; } .hub-top small { display:none; } }
</style>
"""


def _ico(path: str) -> str:
    return ("<div class='hub-ico'><svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='#7fdcf5' stroke-width='1.8' "
            f"stroke-linecap='round' stroke-linejoin='round'>{path}</svg></div>")


ICONS = {
    "chat": "<path d='M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z'/>",
    "bell": "<path d='M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9'/><path d='M13.7 21a2 2 0 0 1-3.4 0'/>",
    "plug": "<path d='M9 2v6M15 2v6M6 8h12v4a6 6 0 0 1-12 0z'/><path d='M12 18v4'/>",
    "grid": "<rect x='3' y='3' width='7' height='7' rx='1'/><rect x='14' y='3' width='7' height='7' rx='1'/><rect x='3' y='14' width='7' height='7' rx='1'/><rect x='14' y='14' width='7' height='7' rx='1'/>",
    "chip": "<rect x='6' y='6' width='12' height='12' rx='2'/><path d='M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4'/>",
    "shield": "<path d='M12 2l8 3v6c0 5-3.5 9-8 11-4.5-2-8-6-8-11V5z'/><path d='M9 12l2 2 4-4'/>",
    "user": "<circle cx='12' cy='8' r='4'/><path d='M4 21a8 8 0 0 1 16 0'/>",
    "cog": "<circle cx='12' cy='12' r='3'/><path d='M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1'/>",
}


def _card(icon: str, title: str, text: str) -> str:
    return f"<div class='hub-card'>{_ico(ICONS[icon])}<b>{title}</b><span>{text}</span></div>"


BRAND_HTML = (
    "<div class='hub-top'><div class='hub-logo'><div class='hub-mark'>"
    "<svg width='20' height='20' viewBox='0 0 24 24' fill='none' stroke='#fff' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>"
    "<circle cx='12' cy='12' r='2.5'/><circle cx='5' cy='6' r='1.8'/><circle cx='19' cy='6' r='1.8'/><circle cx='5' cy='18' r='1.8'/><circle cx='19' cy='18' r='1.8'/>"
    "<path d='M10 10.5L6.4 7.3M14 10.5l3.6-3.2M10 13.5l-3.6 3.2M14 13.5l3.6 3.2'/></svg></div>"
    f"{APP_NAME}</div><small>Enterprise workspace</small></div>"
)

HERO_HTML = (
    "<div class='hub-brand'><span class='hub-badge'>AI-POWERED WORK HUB</span>"
    "<h1>All your work tools. One intelligent workspace.</h1>"
    "<p class='hub-lead'>AI Assistant will help you to interact with all your tools and act on them from one place, instead of switching between apps.</p>"
    "</div>"
)

SECTIONS_HTML = (
    "<div class='hub-brand'>"
    "<div class='hub-sec'><h2>What is inside</h2><div class='hub-grid'>"
    + _card("chat", "AI Assistant", "Chat with every connected tool. An intent router picks the right specialist agent and playbook for each request. Approval before any change.")
    + _card("bell", "Attention agent", "Scans Jira and Webex every 30 minutes and lists what needs you, newest first.")
    + _card("plug", "Plug-in layer (MCP)", "Add Webex, Jira, GitHub, SonarQube and others from the UI. No code and no redeploy. Git integration is coming soon.")
    + _card("grid", "Integration pages", "Webex spaces, mentions and meetings, Jira issues with due dates, status and comments.")
    + _card("chip", "Your choice of model", "Anthropic, OpenAI, Circuit or any OpenAI-compatible server, selectable per chat.")
    + _card("shield", "Security built in", "Encrypted in transit (TLS), credentials in Vault, role-based access, and master keys in the OS keychain.")
    + "</div></div>"
    "<div class='hub-sec'><h2>Who it is for</h2><div class='hub-grid'>"
    + _card("user", "Everyday users", "Engineers, managers and team leads who live in Webex and Jira and want one place to ask, summarise and follow up.")
    + _card("cog", "Administrators", "Connect integrations, choose the model, and manage users, skills and the credential store. Role-based access keeps these to admins.")
    + "</div></div>"
    "<div class='hub-sec'><h2>Why use it</h2><ul class='hub-why'>"
    "<li><b>One place, fewer tabs.</b> Ask across Webex and Jira instead of switching apps.</li>"
    "<li><b>Nothing important is missed.</b> Mentions, due dates and waiting replies are gathered for you.</li>"
    "<li><b>You stay in control.</b> Reading is automatic; every change shows an approval card first.</li>"
    "<li><b>Extensible.</b> A new tool is a new MCP server, added from the UI.</li>"
    "<li><b>Safe by design.</b> Secrets never appear in the UI, and traffic is encrypted.</li></ul></div>"
    f"<div class='hub-trust'><span class='hub-legal'>{html.escape(notice())}</span></div></div>"
)


def render():
    st.markdown(CSS, unsafe_allow_html=True)
    cfg = api.public_get("/api/auth/config")
    st.markdown(BRAND_HTML, unsafe_allow_html=True)
    left, right = st.columns([1.6, 1])
    with left:
        st.markdown(HERO_HTML, unsafe_allow_html=True)

    with right:
        if st.session_state.pop("session_expired", False):
            st.warning("Your session expired. Please sign in again.")
        tabs = st.tabs(["Sign in", "Create account"])

        with tabs[0]:
            st.subheader("Welcome back")
            st.markdown('<p class="hub-welcome">Sign in to your workspace.</p>', unsafe_allow_html=True)
            with st.form("login"):
                email = st.text_input("Email", autocomplete="username")
                pw = st.text_input("Password", type="password", autocomplete="current-password")
                if st.form_submit_button("Sign in", type="primary", use_container_width=True):
                    try:
                        session.sign_in(api.public_post("/api/auth/login", {"email": email, "password": pw}))
                    except api.ApiError as e:
                        st.error(e.detail if isinstance(e.detail, str) else "Invalid input")

        with tabs[1]:
            if not cfg["registration_open"]:
                st.info("Registration is closed. Ask an administrator to create your account.")
            else:
                st.subheader("Create your account")
                if cfg["first_user"]:
                    st.info("No accounts exist yet. The first account becomes the **administrator**.")
                with st.form("register"):
                    name = st.text_input("Name")
                    email = st.text_input("Email", key="reg_email")
                    pw = st.text_input("Password (min 10 characters)", type="password", key="reg_pw",
                                       autocomplete="new-password")
                    pw2 = st.text_input("Confirm password", type="password", autocomplete="new-password")
                    if st.form_submit_button("Create account", type="primary", use_container_width=True):
                        if pw != pw2:
                            st.error("Passwords do not match")
                        else:
                            try:
                                session.sign_in(api.public_post(
                                    "/api/auth/register", {"email": email, "password": pw, "display_name": name}))
                            except api.ApiError as e:
                                st.error(e.detail if isinstance(e.detail, str) else "Check the email and password")

        for p in cfg["providers"]:
            if p["id"] != "local":  # SSO buttons render here later
                st.divider()
                st.button(f"Continue with {p['label']}", use_container_width=True, disabled=True)
        st.markdown('<p class="hub-foot">Protected by TLS and role-based access. Contact your administrator for access.</p>', unsafe_allow_html=True)

    st.markdown(SECTIONS_HTML, unsafe_allow_html=True)  # full width, below the hero and the sign-in card
