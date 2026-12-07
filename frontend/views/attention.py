import html
from datetime import date, datetime

import streamlit as st

from core import api_client as api
from core.time_utils import elapsed_seconds
from views import notifications

KIND = {"mention": "Mentioned you", "direct": "Waiting for your reply", "thread": "Thread reply", "assigned": "Assigned to you",
        "due": "Due date", "meeting": "Meeting starting soon", "invite": "New meeting", "review": "Review requested", "feedback": "Feedback on your pull request", "reply": "Reply to your review", "blocked": "Blocked", "watching": "Watching"}
SOURCE_ICON = {"webex": ":material/forum:", "jira": ":material/task_alt:", "github": ":material/merge:"}

STYLE = """<style>
.block-container{max-width:none !important;padding-left:1.5rem !important;padding-right:1.5rem !important}
.att-pill{display:inline-block;padding:.05rem .55rem;border-radius:999px;font-size:.72rem;font-weight:600;margin-right:.4rem}
.att-hi{background:#FDE8E8;color:#9B1C1C}.att-mid{background:#FEF3C7;color:#92400E}.att-lo{background:#E8EEF7;color:#35507A}
.att-due-red{background:#FDE2E2;color:#B91C1C}.att-due-orange{background:#FFE9D2;color:#C2410C}.att-due-green{background:#DCF5E3;color:#15803D}
.att-status{display:inline-block;padding:.05rem .55rem;border-radius:6px;font-size:.72rem;font-weight:600;margin-right:.4rem;border:1px solid transparent}
.att-st-todo{background:#EEF1F5;color:#475569;border-color:#D9E0E9}.att-st-progress{background:#E3EEFB;color:#0B3D91;border-color:#C3D8F3}
.att-st-review{background:#EFE8FB;color:#5B2FA3;border-color:#D9CBF1}.att-st-blocked{background:#FDE2E2;color:#B91C1C;border-color:#F5BDBD}.att-st-done{background:#DCF5E3;color:#15803D;border-color:#B6E6C5}
.att-meta{color:#7B8AA0;font-size:.78rem}
.att-nodue{color:#9AA7B8;font-size:.72rem;margin-right:.4rem}
.att-reason{color:#46566B;font-size:.9rem;margin-top:.2rem}
.att-new{width:8px;height:8px;border-radius:50%;background:#0B5FD6;display:inline-block;margin-right:.35rem}
[class*="st-key-attcard-"]{border:1px solid #E3E9F2;border-radius:12px;padding:.7rem .9rem .6rem;background:#fff;margin-bottom:.15rem}
[class*="st-key-attcard-"] .stButton button,[class*="st-key-attcard-"] .stLinkButton a,[class*="st-key-attcard-"] [data-testid="stPopover"] button{min-height:2.3rem;padding:0 .4rem}
[class*="st-key-attcard-"] [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
.att-body{padding-bottom:.45rem;line-height:1.5}
.att-title{font-size:1rem}
.att-meta{margin-top:.2rem}
</style>"""


def _today() -> date:
    return datetime.utcnow().date()


def status_chip(meta: dict) -> str:
    """A Jira item's current status (To Do, In Progress, ...) as a chip, coloured by what kind of state it is."""
    name = (meta.get("status") or "").strip()
    if not name:
        return ""
    low = name.lower()
    kind = ("blocked" if "block" in low or "impediment" in low else "done" if any(w in low for w in ("done", "closed", "resolved", "complete"))
            else "review" if any(w in low for w in ("review", "test", "qa", "verif", "validat")) else "progress" if any(w in low for w in ("progress", "develop", "doing", "implement"))
            else "todo")
    return f'<span class="att-status att-st-{kind}">{html.escape(name)}</span>'


def due_chip(meta: dict) -> str:
    """A Jira item's due date as a coloured chip: red when breached, orange when due within a day (today or tomorrow), green
    otherwise; plain text when the issue has no due date."""
    if "due" not in meta:  # not a Jira item
        return ""
    if not meta["due"]:
        return '<span class="att-nodue">No due date</span>'
    try:
        d = date.fromisoformat(meta["due"])
    except ValueError:
        return ""
    days = (d - _today()).days
    css = "att-due-red" if days < 0 else "att-due-orange" if days <= 1 else "att-due-green"
    when = d.strftime("%b %d") if d.year == _today().year else d.strftime("%b %d %Y")
    note = f"overdue by {-days} day{'s' if days != -1 else ''}" if days < 0 else "due today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}"
    return f'<span class="att-pill {css}">Due {html.escape(when)} · {note}</span>'


def ago(iso: str | None) -> str:
    if not iso:
        return "never"
    try:
        secs = elapsed_seconds(iso)
    except ValueError:
        return iso
    if secs < 90:
        return "just now"
    mins = int(secs // 60)
    return f"{mins} min ago" if mins < 90 else f"{mins // 60} h ago" if mins < 2880 else f"{mins // 1440} days ago"


def level(priority: int) -> tuple[str, str]:
    return ("Urgent", "att-hi") if priority >= 75 else ("Important", "att-mid") if priority >= 50 else ("FYI", "att-lo")


def source_names(*, full: bool = False) -> dict[str, str]:
    """Integration id -> display name, optionally keeping the connection's suffix."""
    try:
        return {p["id"]: p["name"] if full else p["name"].split(" (")[0].strip() or p["name"] for p in api.get("/api/plugins")}
    except Exception:  # noqa: BLE001  the page still works with the ids
        return {}


def source_label(source: str, names: dict[str, str] | None = None) -> str:
    return (names or {}).get(source) or source.replace("-bridge", "").replace("-", " ").title()


def prompts(it: dict) -> dict[str, str]:
    """What the buttons on an item ask the assistant."""
    m = it["meta"]
    if m.get("issue_key"):
        return {"Summarise": f"Summarize {m['issue_key']}: its goal, status and what is needed from me.",
                "Comment": f"Draft a comment for {m['issue_key']} about where it stands and show it to me before posting."}
    if m.get("repo") and m.get("number"):
        pr = f"{m['repo']}#{m['number']}"
        return {"Summarise": f"Show the review comments on pull request {pr}, newest first, and tell me what I need to do."}
    space = m.get("space", "this space")
    who = m.get("from_email") or "the sender"
    ask = {"Summarise": f"Summarize the conversation in the Webex space '{space}' from the last 2 days and tell me what I need to answer."}
    ask["Reply"] = f"Draft a reply to {who} in the Webex space '{space}' and show it to me before sending."
    return ask


def ask_assistant(text: str) -> None:
    """Open a new chat with this request already sent."""
    st.session_state["chat_prompt"] = text
    st.session_state["chat_sid"] = None
    page = (st.session_state.get("_pages") or {}).get("chat")
    if page:
        st.switch_page(page)


def _act(path: str, ids: list[str], **extra) -> None:
    try:
        api.post(path, {"ids": ids, **extra})
    except api.ApiError as e:
        st.session_state["att_error"] = e.detail


ASK_ICON = {"Summarise": ":material/summarize:", "Comment": ":material/add_comment:", "Reply": ":material/reply:"}


def _card(it: dict, names: dict[str, str] | None = None) -> None:
    """Title, reason and meta on the left (all the width it can get); compact icon buttons with tooltips on the right."""
    label, css = level(it["priority"])
    with st.container(key=f"attcard-{it['id']}"):
        body, actions = st.columns([11, 3], vertical_alignment="center")
        with body:
            e = html.escape  # titles and reasons come from other systems: never put them in the page as raw HTML
            dot = '<span class="att-new"></span>' if it["status"] == "new" else ""
            reason = it["why"] or it["detail"]
            st.markdown(
                f'<div class="att-body"><div class="att-title">{dot}<span class="att-pill {css}">{label}</span>{status_chip(it["meta"])}{due_chip(it["meta"])}<b>{e(it["title"])}</b></div>'
                + (f'<div class="att-reason">{e(reason)}</div>' if reason else "")
                + f'<div class="att-meta">{e(source_label(it["source"], names))} · {e(KIND.get(it["kind"], it["kind"]))} · '
                  f'latest activity {e(ago(it.get("activity_at") or it["first_seen"]))}</div></div>',
                unsafe_allow_html=True)
        with actions:
            asks = prompts(it)
            cols = st.columns(len(asks) + 3)
            for col, (name, text) in zip(cols, asks.items()):
                if col.button("", icon=ASK_ICON.get(name, ":material/chat:"), key=f"att_ask_{name}_{it['id']}", use_container_width=True,
                              help=f"{name}: ask the assistant"):
                    ask_assistant(text)
            if it["meta"].get("url"):
                cols[len(asks)].link_button("", it["meta"]["url"], icon=":material/open_in_new:", use_container_width=True, help="Open in the source")
            if cols[len(asks) + 1].button("", icon=":material/check:", key=f"att_done_{it['id']}", use_container_width=True,
                                          help="Done: hide until there is new activity"):
                _act("/api/attention/done", [it["id"]])
                st.rerun()
            with cols[len(asks) + 2].popover("", icon=":material/snooze:", use_container_width=True, help="Snooze"):
                for text, hours in (("1 hour", 1), ("4 hours", 4), ("Tomorrow", 24)):
                    if st.button(text, key=f"att_snz_{hours}_{it['id']}", use_container_width=True):
                        _act("/api/attention/snooze", [it["id"]], hours=hours)
                        st.rerun()


def render():
    if st.session_state.get("notif_unseen"):  # the bell showed unseen ones: looking at the list is what they ask for
        notifications.mark_seen()
    st.markdown(STYLE, unsafe_allow_html=True)
    status = api.get("/api/attention/status")
    head, scan, seen = st.columns([8, 1.3, 1.6], vertical_alignment="center")
    head.title("Attention")
    if scan.button("Scan now", icon=":material/refresh:", use_container_width=True, key="att_scan"):
        try:
            with st.spinner("Looking through your tools..."):
                status = api.post("/api/attention/scan", timeout=300)
        except api.ApiError as e:
            st.session_state["att_error"] = e.detail
    if seen.button("Mark all seen", icon=":material/done_all:", use_container_width=True, key="att_seen"):
        api.post("/api/attention/seen")
        st.rerun()
    if err := st.session_state.pop("att_error", None):
        st.error(err)
    if not status["enabled"]:
        st.info("The background scan is switched off. Turn it on under Admin → Integrations → General (Attention agent).")
    st.caption(f"What needs you across your connected tools · last scan {ago(status['last_finished'])} · every {status['interval_minutes']} min")
    full_names = source_names(full=True)
    names = {sid: name.split(" (")[0].strip() or name for sid, name in full_names.items()}
    failed = {k: v["error"] for k, v in (status["summary"] or {}).items() if "error" in v}
    if failed:
        st.warning("Some sources could not be scanned and keep their last results: " + "; ".join(f"{source_label(k, full_names)} [{k}] ({v})" for k, v in failed.items()))

    items = api.get("/api/attention")
    sources = sorted({i["source"] for i in items})
    m1, m2, m3, _ = st.columns([1, 1, 1, 7])
    m1.metric("Open", status["open"])
    m2.metric("New", status["new"])
    m3.metric("Urgent", sum(1 for i in items if i["priority"] >= 75))
    pick = st.segmented_control("Source", ["All", *sources], default="All", key="att_source", format_func=lambda s: s if s == "All" else source_label(s, names),
                                label_visibility="collapsed") or "All"
    shown = [i for i in items if pick == "All" or i["source"] == pick]
    if not shown:
        st.success("Nothing needs your attention right now." if status["last_finished"] else "No scan has run yet. Click Scan now.")
    for it in shown:
        _card(it, names)
