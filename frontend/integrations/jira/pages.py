"""Jira Issues: one bordered card per issue with its link, status, due date, scrum team, people, description, acceptance criteria and
comments, and a box to comment. Everything from Jira is shown as plain text."""
import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from core import api_client as api
from core import notify
from core import tz as tzmod
from views.attention import due_chip, status_chip

VIEWS = {"assigned": "Assigned to me", "watching": "Watching", "reported": "Reported by me", "recent": "Recently updated", "custom": "Custom JQL"}
SHORT = 700  # characters of a description shown before "Show full text"

STYLE = """<style>
.block-container{max-width:none !important;padding-left:1.5rem !important;padding-right:1.5rem !important}
[class*="st-key-jiracard-"]{border:1px solid #D5DEEA !important;border-radius:8px !important;background:#fff;padding:0 !important;gap:0 !important;margin-bottom:.9rem;
  box-shadow:0 1px 3px rgba(20,35,58,.07);overflow:hidden}
[class*="st-key-jiracard-"] [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
[class*="st-key-jiracard-"] [data-testid="stExpander"]{margin:.2rem 1rem .9rem;border-color:#E3E9F2}
.jx-head{display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;padding:.85rem 1.1rem .8rem;background:#F6F8FC;border-bottom:1px solid #E3E9F2}
.jx-keyrow{display:flex;align-items:center;gap:.6rem;margin-bottom:.2rem}
.jx-key{font-weight:700;font-size:.95rem;color:#0B3D91 !important;text-decoration:none !important}
.jx-key:hover{text-decoration:underline !important}
.jx-type{font-size:.7rem;font-weight:700;letter-spacing:.05em;text-transform:uppercase;color:#6B7B90}
.jx-summary{font-size:1.08rem;font-weight:600;color:#14233A;line-height:1.35}
.jx-side{display:flex;align-items:center;gap:.6rem;flex:none}
.jx-open{display:inline-block;padding:.3rem .75rem;border:1px solid #C6D2E3;border-radius:6px;background:#fff;color:#0B3D91 !important;font-size:.8rem;font-weight:600;text-decoration:none !important;white-space:nowrap}
.jx-open:hover{background:#EEF3FB}
.jx-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.7rem 1.2rem;padding:.85rem 1.1rem .5rem}
.jx-fl{display:block;font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#7B8AA0;margin-bottom:.15rem}
.jx-fv{display:block;font-size:.88rem;color:#1F2D3D}
.jx-fv .att-pill{margin:0}
.jx-muted{color:#9AA7B8}
.jx-labels{padding:.1rem 1.1rem .6rem}
.jx-chip{display:inline-block;padding:.05rem .55rem;border-radius:6px;font-size:.72rem;font-weight:600;margin:0 .35rem .2rem 0;background:#EEF1F5;color:#475569;border:1px solid #D9E0E9}
.jx-body{display:grid;grid-template-columns:1fr 1fr;gap:.9rem;padding:.4rem 1.1rem 1rem}
@media (max-width:900px){.jx-body{grid-template-columns:1fr}}
.jx-panel{border:1px solid #E3E9F2;border-radius:6px;background:#FBFCFE;padding:.7rem .85rem;min-height:5rem}
.jx-plabel{font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#5B6B7F;margin-bottom:.4rem}
.jx-ptext{font-size:.88rem;line-height:1.55;color:#1F2D3D;white-space:pre-wrap;word-break:break-word}
.jx-panel details{margin-top:.5rem}
.jx-panel summary{cursor:pointer;font-size:.78rem;font-weight:600;color:#0B3D91}
.jx-comment{display:flex;gap:.7rem;padding:.55rem 0;border-bottom:1px solid #EEF2F7}
.jx-avatar{width:30px;height:30px;border-radius:50%;background:#5B6B7F;color:#fff;font-size:.72rem;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.jx-cmeta{font-size:.78rem;color:#6B7B90;margin-bottom:.15rem}.jx-cmeta b{color:#1F2D3D;margin-right:.4rem}
.att-pill{display:inline-block;padding:.05rem .55rem;border-radius:999px;font-size:.72rem;font-weight:600;margin-right:.4rem}
.att-due-red{background:#FDE2E2;color:#B91C1C}.att-due-orange{background:#FFE9D2;color:#C2410C}.att-due-green{background:#DCF5E3;color:#15803D}
.att-nodue{color:#9AA7B8;font-size:.85rem}
.att-status{display:inline-block;padding:.12rem .65rem;border-radius:6px;font-size:.75rem;font-weight:700;border:1px solid transparent}
.att-st-todo{background:#EEF1F5;color:#475569;border-color:#D9E0E9}.att-st-progress{background:#E3EEFB;color:#0B3D91;border-color:#C3D8F3}
.att-st-review{background:#EFE8FB;color:#5B2FA3;border-color:#D9CBF1}.att-st-blocked{background:#FDE2E2;color:#B91C1C;border-color:#F5BDBD}.att-st-done{background:#DCF5E3;color:#15803D;border-color:#B6E6C5}
.jx-p-high{background:#FDE8E8;color:#9B1C1C}.jx-p-med{background:#FEF3C7;color:#92400E}.jx-p-low{background:#E8EEF7;color:#35507A}
</style>"""


def _tz() -> ZoneInfo:
    return tzmod.zone()


def when(iso: str) -> str:
    """Jira's timestamp (2026-10-10T10:00:00.000+0000) in the browser's time zone."""
    try:
        d = datetime.fromisoformat(iso).astimezone(_tz())
    except ValueError:
        return iso[:16]
    return d.strftime("%b %d, %H:%M" if d.year == datetime.now(_tz()).year else "%b %d %Y, %H:%M")


def ago(iso: str) -> str:
    try:
        secs = (datetime.now(timezone.utc) - datetime.fromisoformat(iso).astimezone(timezone.utc)).total_seconds()
    except ValueError:
        return ""
    mins = int(secs // 60)
    return "just now" if mins < 2 else f"{mins} min ago" if mins < 90 else f"{mins // 60} h ago" if mins < 2880 else f"{mins // 1440} days ago"


def person(p: dict | None) -> str:
    return (p or {}).get("name") or "Unassigned"


def _clip(text: str, n: int) -> tuple[str, bool]:
    return (text, False) if len(text) <= n else (text[:n].rstrip() + "…", True)


def _panel(title: str, text: str, empty: str) -> str:
    """A text panel as HTML: the text escaped and shown as written; long text is cut with the rest one click away (<details>)."""
    e = html.escape
    if not text.strip():
        return f'<div class="jx-panel"><div class="jx-plabel">{e(title)}</div><div class="jx-ptext jx-muted">{e(empty)}</div></div>'
    short, cut = _clip(text, SHORT)
    more = f'<details><summary>Show full text</summary><div class="jx-ptext">{e(text)}</div></details>' if cut else ""
    return f'<div class="jx-panel"><div class="jx-plabel">{e(title)}</div><div class="jx-ptext">{e(short)}</div>{more}</div>'


def _fact(label: str, value_html: str) -> str:
    return f'<div><span class="jx-fl">{html.escape(label)}</span><span class="jx-fv">{value_html}</span></div>'


def _initials(name: str) -> str:
    parts = [p for p in (name or "").replace(".", " ").split() if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def _comment_html(c: dict) -> str:
    e = html.escape
    return (f'<div class="jx-comment"><div class="jx-avatar">{e(_initials(c["author"]))}</div><div><div class="jx-cmeta"><b>{e(c["author"] or "unknown")}</b>'
            f'{e(when(c["created"]))}</div><div class="jx-ptext">{e(c["body"])}</div></div></div>')


def _post_comment(key: str) -> None:
    """Callback of the Post button: post, then refresh the card and empty the box."""
    body = st.session_state.get(f"jira_ct_{key}", "").strip()
    try:
        res = api.post(f"/api/jira/issues/{key}/comments", {"body": body, "confirm": True})
    except api.ApiError as e:
        st.session_state["jira_error"] = f"Could not comment on {key}: {e.detail}"
        return
    st.session_state["jira_updated"] = {**st.session_state.get("jira_updated", {}), key: res["issue"]}
    st.session_state[f"jira_ct_{key}"] = ""
    st.session_state[f"jira_cok_{key}"] = False
    st.session_state["jira_toast"] = f"Comment posted on {key}"


def _card(i: dict) -> None:
    e = html.escape
    key = i["key"]
    ok_url = i["url"].startswith("http")
    prio = i["priority"]
    pcss = "jx-p-high" if prio.lower() in ("highest", "high", "blocker", "critical") else "jx-p-med" if prio.lower() == "medium" else "jx-p-low"
    dash = '<span class="jx-muted">—</span>'
    team = e(i["scrum_team"]) if i["scrum_team"] else dash
    upd = f'{e(when(i["updated"]))} <span class="jx-muted">· {e(ago(i["updated"]))}</span>' if ago(i["updated"]) else e(when(i["updated"])) or dash
    with st.container(key=f"jiracard-{key}"):
        st.markdown(
            f'<div class="jx-head"><div><div class="jx-keyrow">'
            + (f'<a class="jx-key" href="{e(i["url"])}" target="_blank" rel="noopener noreferrer">{e(key)}</a>' if ok_url else f'<span class="jx-key">{e(key)}</span>')
            + f'<span class="jx-type">{e(i["issue_type"])}</span></div><div class="jx-summary">{e(i["summary"])}</div></div>'
            f'<div class="jx-side">{status_chip({"status": i["status"]})}'
            + (f'<a class="jx-open" href="{e(i["url"])}" target="_blank" rel="noopener noreferrer">Open in Jira ↗</a>' if ok_url else "")
            + '</div></div>'
            '<div class="jx-facts">'
            + _fact("Assignee", e(person(i["assignee"])) if i["assignee"] else '<span class="jx-muted">Unassigned</span>')
            + _fact("Reporter", e(person(i["reporter"])) if i["reporter"] else dash)
            + _fact("Scrum team", team)
            + _fact("Due date", due_chip({"due": i["due"]}))
            + _fact("Priority", f'<span class="att-pill {pcss}">{e(prio)}</span>' if prio else dash)
            + _fact("Updated", upd)
            + _fact("Created", e(when(i["created"])) if i["created"] else dash)
            + '</div>'
            + (f'<div class="jx-labels">{"".join(f"<span class=jx-chip>{e(x)}</span>" for x in i["labels"][:8])}</div>' if i["labels"] else "")
            + f'<div class="jx-body">{_panel("Description", i["description"], "No description.")}'
              f'{_panel("Acceptance criteria", i["acceptance_criteria"], "No acceptance criteria found.")}</div>',
            unsafe_allow_html=True)
        with st.expander(f"Comments ({i['comment_count']})"):
            if not i["comments"]:
                st.caption("No comments yet.")
            else:  # newest first
                st.markdown("".join(_comment_html(c) for c in i["comments"]), unsafe_allow_html=True)
            st.text_area("Add a comment", key=f"jira_ct_{key}", placeholder="Write a comment…", height=90)
            ok = st.checkbox("I confirm posting this comment as me", key=f"jira_cok_{key}")
            st.button("Post comment", key=f"jira_post_{key}", type="primary", on_click=_post_comment, args=(key,),
                      disabled=not (st.session_state.get(f"jira_ct_{key}", "").strip() and ok))


def _load(params: dict, token: str = "") -> dict:
    return api.get("/api/jira/issues", **{**params, **({"page_token": token} if token else {})})


def _issues(*, title: str, fixed_view: str | None, state_key: str) -> None:
    """Shared rendering for the Issues page (every view, switchable) and the Assigned page (locked to 'assigned')."""
    st.markdown(STYLE, unsafe_allow_html=True)
    st.title(title)
    if t := st.session_state.pop("jira_toast", None):
        notify.toast(t)
    if err := st.session_state.pop("jira_error", None):
        st.error(err)

    params: dict = {"limit": 20}
    if fixed_view is None:
        # who: an email lists everything assigned to that person; empty means the usual views of the connected account
        with st.form("jira_email_form", border=False):
            c1, c2, c3 = st.columns([6, 2, 1.3], vertical_alignment="bottom")
            typed = c1.text_input("Show issues assigned to", value=st.session_state.get("jira_email", ""), placeholder="name@company.com  (leave empty for your own views)")
            done = c2.checkbox("Include closed issues", value=st.session_state.get("jira_done", False))
            if c3.form_submit_button("Show", type="primary", use_container_width=True):
                st.session_state["jira_email"], st.session_state["jira_done"] = typed.strip(), done
        email, include_done = st.session_state.get("jira_email", ""), st.session_state.get("jira_done", False)

        if email:
            a, b = st.columns([6, 1.3], vertical_alignment="center")
            a.info(f"Showing issues assigned to **{email}**" + (" (including closed)" if include_done else ""))
            if b.button("Show mine instead", key="jira_clear", use_container_width=True):
                st.session_state["jira_email"] = ""
                st.rerun()
            params.update(email=email, include_done=include_done)
        else:
            view = st.segmented_control("View", list(VIEWS), default="assigned", format_func=VIEWS.get, key="jira_view", label_visibility="collapsed") or "assigned"
            params["view"] = view
            if view == "custom":
                params["jql"] = st.text_input("JQL", key="jira_jql", placeholder='project = ABC AND status = "In Progress"')
    else:
        params["view"] = fixed_view
    q = st.text_input("Search in these issues", key=f"{state_key}_q", placeholder="Search text", label_visibility="collapsed")
    if q.strip():
        params["q"] = q.strip()

    state = st.session_state.get(state_key)
    if not state or state["params"] != params:  # a different question: start again from the first page
        try:
            data = _load(params)
        except api.ApiError as e:
            st.session_state.pop(state_key, None)
            (st.warning if e.status in (409, 422) else st.error)(e.detail if isinstance(e.detail, str) else "Jira could not be reached")
            return
        state = st.session_state[state_key] = {"params": params, "issues": data["issues"], "token": data["next_page_token"], "total": data["total"], "jql": data["jql"]}
    updated = st.session_state.get("jira_updated", {})
    shown = [updated.get(i["key"], i) for i in state["issues"]]
    n = len(shown)
    count = f"{n} of {state['total']} issues" if state["total"] >= n > 0 else f"{n} issue{'s' if n != 1 else ''}"  # Jira Cloud often cannot say how many there are
    st.caption(f"{count}{' · more available' if state['token'] else ''} · newest activity first")
    if not shown:
        st.info("No issues match.")
    for i in shown:
        _card(i)
    if state["token"] and st.button("Load more", key=f"{state_key}_more"):
        try:
            more = _load(state["params"], state["token"])
        except api.ApiError as e:
            st.error(e.detail)
        else:
            state["issues"] += more["issues"]
            state["token"] = more["next_page_token"]
            st.rerun()


def issues() -> None:
    _issues(title="Jira issues", fixed_view=None, state_key="jira_list")


def assigned() -> None:
    """A dedicated 'Assigned to me' view, listed separately in the sidebar like Webex's Spaces/Mentions/Summaries."""
    _issues(title="Assigned to me", fixed_view="assigned", state_key="jira_assigned_list")
