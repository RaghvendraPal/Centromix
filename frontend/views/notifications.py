"""Notifications in the browser: a bell in the top right with the number of unseen ones, a toast for each new one, and the number in the
tab title. It asks the hub's feed every POLL seconds (a Streamlit fragment, so only this part reruns). The desktop app reads the same feed."""
import html

import streamlit as st
import streamlit.components.v1 as components
from streamlit.errors import StreamlitAPIException

from core import api_client as api
from core import session
from core.time_utils import elapsed_seconds
from core.legal import APP_NAME

POLL = "30s"
TOASTS = 3  # at most this many toasts at once; the bell has them all
APP_TITLE = APP_NAME
KIND_ICON = {"mention": ":material/alternate_email:", "direct": ":material/mail:", "review": ":material/rate_review:", "feedback": ":material/chat:", "reply": ":material/reply:",
             "meeting": ":material/videocam:", "assigned": ":material/assignment_ind:", "due": ":material/event:", "blocked": ":material/block:", "more": ":material/more_horiz:"}

STYLE = """<style>
.st-key-notif_bell{position:fixed;top:.55rem;right:6.9rem;z-index:1000002;width:auto !important}
.st-key-notif_bell [data-testid="stPopover"] button{width:2.4rem;height:2.4rem;min-height:0;padding:0;border-radius:50% !important;background:#fff !important;border:1px solid #D5DEEA !important;box-shadow:0 1px 4px rgba(13,39,77,.2)}
.st-key-notif_bell [data-testid="stPopoverButton"] > div > div[aria-hidden="true"]{display:none !important}
.st-key-notif_bell [data-testid="stPopoverButton"] > div{margin:0 !important;width:100%;gap:0;justify-content:center}
.st-key-notif_bell [data-testid="stPopoverButton"] [data-testid="stMarkdownContainer"]{display:none !important}  /* the empty label would push the icon off centre */
.st-key-notif_bell [data-testid="stPopoverButton"] span{margin:0 !important}
.st-key-notif_bell [data-testid="stPopover"] button [data-testid="stIconMaterial"]{color:#0B3D91;font-size:1.25rem}
.st-key-notif_bell [data-testid="stElementContainer"]:has(.nb-badge){position:absolute !important;top:0;right:0;width:0;height:0;overflow:visible}  /* the count sits on the bell's corner */
.nb-badge{position:absolute;top:-5px;right:-5px;min-width:18px;height:18px;padding:0 5px;border-radius:9px;background:#CF2030;color:#fff;font-size:.68rem;font-weight:700;line-height:18px;text-align:center;pointer-events:none;box-shadow:0 0 0 2px #fff}
.nb-group{display:flex;justify-content:space-between;align-items:center;margin:.7rem 0 .1rem;padding-bottom:.2rem;border-bottom:2px solid #D5DEEA;font-size:.72rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#35507A}
.nb-group b{background:#E3EEFB;color:#0B3D91;border-radius:999px;padding:0 .5rem;font-size:.68rem}
.nb-group:first-child{margin-top:.2rem}
.nb-item{padding:.45rem 0;border-bottom:1px solid #EEF2F7}.nb-item:last-child{border-bottom:0}
.nb-title{font-size:.88rem;font-weight:600;color:#14233A;line-height:1.3}.nb-sub{font-size:.76rem;color:#6B7B90}
.nb-new .nb-title:before{content:"";display:inline-block;width:7px;height:7px;border-radius:50%;background:#0B5FD6;margin-right:.4rem;vertical-align:middle}
</style>"""


def ago(iso: str) -> str:
    try:
        secs = elapsed_seconds(iso)
    except ValueError:
        return ""
    return "just now" if secs < 90 else f"{int(secs // 60)} min ago" if secs < 5400 else f"{int(secs // 3600)} h ago" if secs < 172800 else f"{int(secs // 86400)} days ago"


def fetch(after: int | None) -> dict | None:
    try:
        return api.get("/api/notifications", **({"after": after} if after is not None else {"recent": 0}))
    except api.ApiError:
        return None  # the bell must never break a page


def recent() -> list[dict]:
    try:
        return api.get("/api/notifications", recent=20)["items"]
    except api.ApiError:
        return []


def mark_seen() -> None:
    try:
        st.session_state["notif_unseen"] = (api.post("/api/notifications/seen", {}) or {}).get("unseen", 0)
    except api.ApiError:
        pass


def groups(items: list[dict]) -> list[tuple[str, list[dict]]]:
    """The notifications grouped by application (Jira, GitHub, Webex ...), the application with the newest one first."""
    out: dict[str, list[dict]] = {}
    for n in items:
        out.setdefault(n.get("source_name") or n.get("source") or "Other", []).append(n)
    return sorted(out.items(), key=lambda kv: max(x["id"] for x in kv[1]), reverse=True)


def toast_text(name: str, items: list[dict]) -> str:
    """One toast per application: the one item itself, or "3 new" and the first titles."""
    if len(items) == 1:
        n = items[0]
        return f'{n["title"]}\n{name}' + (f' · {n["detail"][:90]}' if n.get("detail") else "")
    shown = "; ".join(n["title"] for n in items[:3]) + (f" and {len(items) - 3} more" if len(items) > 3 else "")
    return f"{len(items)} new from {name}\n{shown}"


def tab_title(unseen: int) -> None:
    title = f"({unseen}) {APP_TITLE}" if unseen else APP_TITLE
    components.html(f"<script>try{{window.parent.document.title={title!r}}}catch(e){{}}</script>", height=0)


@st.fragment(run_every=POLL)
def watch(attention_page=None) -> None:
    """Call once per page from the app shell (admins only: the feed is the admin's)."""
    if not session.is_admin():
        return
    last = st.session_state.get("notif_last")
    data = fetch(last)
    if data is None:
        return
    if last is None:  # the first look in this browser session: start from now, never replay old ones
        st.session_state["notif_last"] = data["latest"]
    else:
        st.session_state["notif_last"] = max(last, data["latest"])
        grouped = groups(data["items"])  # one toast per application, so a burst from one system is one toast
        for name, items in grouped[:TOASTS]:
            st.toast(toast_text(name, items), icon=":material/notifications_active:")
        if len(grouped) > TOASTS:
            st.toast(f"{sum(len(i) for _, i in grouped[TOASTS:])} more from {len(grouped) - TOASTS} other applications", icon=":material/more_horiz:")
    unseen = data["unseen"]
    st.session_state["notif_unseen"] = unseen
    st.markdown(STYLE, unsafe_allow_html=True)
    with st.container(key="notif_bell"):
        with st.popover(" ", icon=":material/notifications:", help="Notifications"):
            items = recent()
            st.markdown("**Notifications**" + (f" · {unseen} new" if unseen else ""))
            if not items:
                st.caption("Nothing yet. New things that need your attention show up here and as a toast.")
            st.markdown("".join(
                f'<div class="nb-group"><span>{html.escape(name)}</span>{f"<b>{fresh} new</b>" if (fresh := sum(1 for n in grp if not n["seen"])) else ""}</div>'
                + "".join(f'<div class="nb-item{"" if n["seen"] else " nb-new"}"><div class="nb-title">{html.escape(n["title"])}</div>'
                          f'<div class="nb-sub">{html.escape(ago(n["created_at"]))}</div></div>' for n in grp[:5])
                + (f'<div class="nb-sub">and {len(grp) - 5} more</div>' if len(grp) > 5 else "") for name, grp in groups(items)), unsafe_allow_html=True)
            if attention_page:
                st.page_link(attention_page, label="Open Attention", icon=":material/notifications_active:", use_container_width=True)
            if unseen and st.button("Mark all as seen", key="notif_seen_all", icon=":material/done_all:", use_container_width=True):
                mark_seen()
                try:
                    st.rerun(scope="fragment")  # only the bell redraws
                except StreamlitAPIException:  # this run was a whole-page run, not a fragment run: redraw the page, which does the same
                    st.rerun()
        if unseen:
            st.markdown(f'<span class="nb-badge">{unseen if unseen < 100 else "99+"}</span>', unsafe_allow_html=True)
    tab_title(unseen)
