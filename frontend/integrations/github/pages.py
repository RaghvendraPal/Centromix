"""GitHub pages (github.com or GitHub Enterprise, whichever server the integration points at): My repositories, Pull requests and
Review comments, as cards. Each takes the id of its integration, so two connected servers get two separate sets of pages.
Everything from GitHub is shown as plain text."""
import html
import re

import streamlit as st

from core import api_client as api
from views.attention import ago

RELATIONS = {"I opened, reviewed or commented on": "contributed", "I opened": "authored", "I reviewed": "reviewed", "I commented on": "commented",
             "My review is requested": "review_requested", "Assigned to me": "assigned"}
STATES = {"Open": "open", "Merged": "merged", "Closed": "closed", "All": "all"}
SCOPES = {"Comments on my pull requests": "on_my_prs", "My comments on others' pull requests": "by_me"}
DAYS = {"3 days": 3, "7 days": 7, "14 days": 14, "30 days": 30}
ROLE_ORDER = ["admin", "maintain", "write", "triage", "read"]

STYLE = """<style>
.block-container{max-width:none !important;padding-left:1.5rem !important;padding-right:1.5rem !important}
.gh-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:.8rem}
.gh-card{border:1px solid #D5DEEA;border-radius:8px;background:#fff;box-shadow:0 1px 3px rgba(20,35,58,.07);padding:.8rem 1rem;margin-bottom:.8rem}
.gh-grid .gh-card{margin-bottom:0}
.gh-head{display:flex;justify-content:space-between;gap:.8rem;align-items:flex-start}
.gh-name{font-weight:700;font-size:.98rem;color:#0B3D91 !important;text-decoration:none !important;word-break:break-word}
.gh-name:hover{text-decoration:underline !important}
.gh-title{font-size:1.02rem;font-weight:600;color:#14233A;line-height:1.35}
.gh-sub{font-size:.8rem;color:#6B7B90;margin-top:.25rem}
.gh-desc{font-size:.86rem;color:#33445A;margin-top:.45rem;line-height:1.45}
.gh-chip{display:inline-block;padding:.05rem .55rem;border-radius:6px;font-size:.72rem;font-weight:700;margin:0 .3rem .2rem 0;background:#EEF1F5;color:#475569;border:1px solid #D9E0E9}
.gh-open{background:#DCF5E3;color:#15803D;border-color:#B6E6C5}.gh-merged{background:#EFE8FB;color:#5B2FA3;border-color:#D9CBF1}
.gh-closed{background:#FDE2E2;color:#B91C1C;border-color:#F5BDBD}.gh-draft{background:#EEF1F5;color:#475569}
.gh-role{background:#E3EEFB;color:#0B3D91;border-color:#C3D8F3}.gh-priv{background:#FFF3D6;color:#92400E;border-color:#F3DDA3}
.gh-fb{border-top:1px solid #EEF2F7;padding:.55rem 0 .1rem;margin-top:.55rem}
.gh-meta{font-size:.78rem;color:#6B7B90;margin-bottom:.15rem}.gh-meta b{color:#1F2D3D;margin-right:.35rem}
.gh-text{font-size:.88rem;line-height:1.5;color:#1F2D3D;white-space:pre-wrap;word-break:break-word}
.gh-where{font-family:ui-monospace,Menlo,monospace;font-size:.74rem;color:#35507A;background:#EEF3FB;border-radius:4px;padding:0 .35rem;margin-left:.3rem}
.gh-action{background:#FDE2E2;color:#B91C1C;border-color:#F5BDBD;text-transform:uppercase;letter-spacing:.04em}
.gh-todo{margin:.6rem 0 .1rem;padding:.5rem .75rem;border:1px solid #F5BDBD;border-left:4px solid #B91C1C;border-radius:6px;background:#FFF5F5;color:#7F1D1D;font-size:.88rem;line-height:1.45}
.gh-todo b{color:#B91C1C}
.gh-diff{margin:.5rem 0 .3rem;padding:.4rem .6rem;background:#F6F8FA;border:1px solid #E3E9F2;border-radius:6px;font:12px/1.45 ui-monospace,Menlo,monospace;white-space:pre-wrap;overflow-x:auto}
.gh-add{background:#E6FFEC;display:block}.gh-del{background:#FFEBE9;display:block}
[data-testid="stMarkdownContainer"] [data-testid="stHeadingWithActionElements"] :is(h1,h2,h3,h4){font-size:1.02rem !important;font-weight:700 !important;border:0 !important;padding:0 !important;margin:.7rem 0 .25rem !important;letter-spacing:0;line-height:1.3}
[data-testid="stMarkdownContainer"] table{font-size:.88rem}
[class*="st-key-gh_title_"] [data-testid="stHeadingWithActionElements"] h1{font-size:1.5rem !important;font-weight:600 !important;line-height:2.5rem !important;height:2.5rem;padding:0 !important;border:0 !important;margin:0 !important;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
[class*="st-key-gh_title_"] [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
[class*="st-key-ghhdr_"] [data-testid="stHorizontalBlock"]{gap:.5rem !important;align-items:center}
[class*="st-key-ghhdr_"] [data-testid="stColumn"]:first-child{flex:1 1 auto !important;width:auto !important;min-width:0 !important}
[class*="st-key-ghhdr_"] [data-testid="stColumn"]:not(:first-child){flex:0 0 auto !important;width:auto !important;min-width:0 !important}
.gh-right{text-align:right}.gh-right .gh-chip{white-space:nowrap;margin:0;position:relative;top:-3.4px}  /* centred on the button beside it */
[data-testid="stColumn"]:has(.gh-right) [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
[class*="st-key-ghopen_"] button{min-height:0 !important;height:22px !important;padding:0 .6rem !important;border-radius:6px !important;line-height:1 !important}
[class*="st-key-ghopen_"] button p{font-size:.72rem !important;font-weight:700 !important;line-height:1 !important}
[class*="st-key-ghopen_"] button [data-testid="stIconMaterial"]{font-size:.95rem !important}
.gh-hr{border:0;border-top:1px solid #EEF2F7;margin:.5rem 0}
.gh-p{margin:0 0 .4rem;white-space:pre-wrap;word-break:break-word}.gh-p:last-child{margin-bottom:0}
.gh-msg{border-top:1px solid #EEF2F7;padding:.6rem 0 .1rem;margin-top:.5rem}
.gh-card > .gh-msg:first-child{border-top:0;margin-top:0;padding-top:.1rem}
.gh-author{font-weight:700;color:#14233A;margin-right:.35rem}
.gh-changes{background:#FDE8E8;color:#9B1C1C;border-color:#F5BDBD}.gh-approved{background:#DCF5E3;color:#15803D;border-color:#B6E6C5}
</style>"""

e = html.escape


def _get(path: str, **params):
    """The answer, or None after showing why there is none (no integration connected, token problem, GitHub unreachable)."""
    try:
        return api.get(path, **params)
    except api.ApiError as err:
        st.error(err.detail if isinstance(err.detail, str) else str(err.detail))
        return None


def _bar(pid: str, name: str, *controls):
    """Page title, a Refresh button on the right, then the filters."""
    top, btn = st.columns([8, 1], vertical_alignment="center")
    with top.container(key=f"gh_title_{pid}"):  # the title box is as tall as a button (see STYLE), so the two line up exactly
        st.title(name)
    again = btn.button("Refresh", icon=":material/refresh:", key=f"gh_refresh_{pid}", use_container_width=True)
    return again


def _plugin_param(pid: str | None) -> dict:
    return {"plugin": pid} if pid else {}


def _fresh(again: bool) -> dict:
    return {"fresh": "true"} if again else {}


def _link(url: str, text: str, cls: str = "gh-name") -> str:
    u = e(url or "", quote=True)
    return f'<a class="{cls}" href="{u}" target="_blank" rel="noopener noreferrer">{e(text)}</a>' if u.startswith("https://") or u.startswith("http://") else e(text)


def _chip(text: str, cls: str = "") -> str:
    return f'<span class="gh-chip {cls}">{e(text)}</span>'


def _show(pid, repo: str, number: int) -> None:
    st.session_state[f"gh_view_{pid}"] = {"repo": repo, "number": number}


def _open(pid, repo: str, number: int, where: str) -> None:
    st.button("Open conversation", icon=":material/forum:", key=f"gh_open_{where}_{pid}_{repo}_{number}", on_click=_show, args=(pid, repo, number))


def _back(pid) -> None:
    st.session_state.pop(f"gh_view_{pid}", None)
    st.session_state.pop(f"gh_exp_{pid}", None)


def _expand(pid, value: bool) -> None:
    st.session_state[f"gh_exp_{pid}"] = value


def md(text: str) -> str:
    """GitHub markdown as Streamlit should render it (checkboxes, tables, lists, code): hidden template notes are dropped and images are
    replaced by their name, so the page never loads a picture from GitHub."""
    t = re.sub(r"<!--.*?-->", "", (text or "").replace("\r\n", "\n"), flags=re.S)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", lambda m: f"*[image{': ' + m.group(1) if m.group(1) else ''}]*", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def _body(text: str) -> None:
    """Markdown from GitHub: rendered by Streamlit with raw HTML switched off, so `<b>` or a script in a comment is shown as text."""
    st.markdown(md(text) or "*(no text)*", unsafe_allow_html=False)


def _meta(m: dict, extra: str = "") -> None:
    st.markdown(f'<div class="gh-meta"><span class="gh-author">{e(m["by"])}</span>{extra}{e(ago(m["at"]))}</div>', unsafe_allow_html=True)


def _diff(hunk: str) -> str:
    rows = "".join(f'<span class="{"gh-add" if l.startswith("+") else "gh-del" if l.startswith("-") else ""}">{e(l) or " "}</span>' for l in hunk.split("\n"))
    return f'<div class="gh-diff">{rows}</div>' if hunk.strip() else ""


def _post(pid, path: str, body: dict, done: str) -> None:
    try:
        api.post(f"{path}?plugin={pid}" if pid else path, {**body, "confirm": True})
        st.toast(done)
        st.rerun()
    except api.ApiError as err:
        st.error(err.detail if isinstance(err.detail, str) else str(err.detail))


def _title(t: dict) -> str:
    """The one-line heading of a conversation (it is the expander's label, so no markup from GitHub text gets in)."""
    where = f'{t["path"]}{":" + str(t["line"]) if t.get("line") else ""}'
    state = "Resolved" if t["resolved"] else "Needs your reply" if t["needs_reply"] else "Unresolved"
    lines = [ln for ln in (t["comments"][0]["text"] if t["comments"] else "").splitlines() if ln.strip()]
    first = re.sub(r"[`*_\[\]()<>#~|\\]", "", " ".join((lines[0] if lines else "").split()))[:70]  # the first line only
    n = len(t["comments"])
    return f'{state} · {where} · {n} comment{"s" if n != 1 else ""}' + (f' · {first}' if first else "")


def _thread(pid, t: dict, me: str, key: str, expanded: bool) -> None:
    with st.expander(_title(t), expanded=expanded, icon=":material/check_circle:" if t["resolved"] else ":material/forum:"):
        flags = (_chip("Resolved" + (f' by {t["resolved_by"]}' if t["resolved_by"] else ""), "gh-open") if t["resolved"] else _chip("Needs your reply", "gh-action") if t["needs_reply"] else _chip("Unresolved"))
        flags += _chip("Outdated", "gh-draft") if t["outdated"] else ""
        st.markdown(f'<div class="gh-head"><span class="gh-where">{e(t["path"])}{":" + str(t["line"]) if t.get("line") else ""}</span><div>{flags}</div></div>{_diff(t["diff"])}',
                    unsafe_allow_html=True)
        for i, c in enumerate(t["comments"]):
            if i:
                st.markdown('<hr class="gh-hr">', unsafe_allow_html=True)
            _meta(c)
            _body(c["text"])
        _actions(pid, t, me, key)


def _actions(pid, t: dict, me: str, key: str) -> None:
    a, b, _ = st.columns([1.1, 2, 3])
    with a.popover("Reply", icon=":material/reply:", use_container_width=True):
        body = st.text_area("Your reply", key=f"gh_rb_{key}", height=110, label_visibility="collapsed", placeholder="Write a reply…")
        st.caption(f"This posts your reply in this conversation on GitHub as **{me}**.")
        if st.button("Post reply", type="primary", key=f"gh_rp_{key}", disabled=not body.strip()):
            _post(pid, "/api/github/pull/reply", {"thread_id": t["id"], "body": body}, "Reply posted")
    verb = "Reopen conversation" if t["resolved"] else "Resolve conversation"
    with b.popover(verb, icon=":material/undo:" if t["resolved"] else ":material/check_circle:", use_container_width=True):
        st.caption(f"This marks the conversation {'unresolved' if t['resolved'] else 'resolved'} on GitHub, as **{me}**.")
        if st.button(f"Yes, {verb.lower()}", type="primary", key=f"gh_rs_{key}"):
            _post(pid, "/api/github/pull/resolve", {"thread_id": t["id"], "resolved": not t["resolved"]}, "Conversation updated")


def conversation(pid, view: dict) -> None:
    """One pull request like GitHub's conversation tab: description, comments, reviews, and review threads with reply and resolve."""
    top, back, again = st.columns([7, 1, 1], vertical_alignment="center")
    back.button("Back", icon=":material/arrow_back:", key=f"gh_back_{pid}", on_click=_back, args=(pid,), use_container_width=True)
    again.button("Refresh", icon=":material/refresh:", key=f"gh_cref_{pid}", use_container_width=True)
    data = _get("/api/github/pull", repo=view["repo"], number=view["number"], **_plugin_param(pid))
    if data is None:
        return
    pr, me, n = data["pr"], data["viewer"], data["counts"]
    with top.container(key=f"gh_title_{pid}"):
        st.title(f'{pr["title"]} #{pr["number"]}')  # same 2.5rem-high title box as the other pages (see STYLE): lines up with Back and Refresh
    decision = {"approved": _chip("Approved", "gh-open"), "changes_requested": _chip("Changes requested", "gh-action"), "review_required": _chip("Review required")}.get(pr["review_decision"], "")
    st.markdown(f'<div class="gh-card"><div class="gh-head"><div>{_chip(pr["state"].title(), "gh-" + pr["state"])}{_chip("Draft", "gh-draft") if pr["draft"] else ""}{decision}'
                f'{"".join(_chip(l, "gh-role") for l in pr["labels"])}</div><div>{_link(pr["url"], "Open on GitHub")}</div></div>'
                f'<div class="gh-sub">{e(pr["repo"])} · <b>{e(pr["author"])}</b> wants to merge <span class="gh-where">{e(pr["head"])}</span> into <span class="gh-where">{e(pr["base"])}</span>'
                f' · {pr["files"]} files, +{pr["additions"]} −{pr["deletions"]} · updated {e(ago(pr["updated_at"]))}</div>'
                + (f'<div class="gh-sub">Review requested from {e(", ".join(pr["requested_reviewers"]))}</div>' if pr["requested_reviewers"] else "") + "</div>", unsafe_allow_html=True)
    if pr["body"]:
        with st.container(border=True):
            _meta({"by": pr["author"], "at": pr["created_at"]}, " opened this · ")
            _body(pr["body"])
    f1, f2, f3, f4 = st.columns([2, 2, 1.3, 1.3], vertical_alignment="center")
    only = f1.toggle("Only unresolved", False, key=f"gh_unres_{pid}")
    newest = f2.toggle("Newest first", False, key=f"gh_newest_{pid}")
    f3.button("Expand all", icon=":material/unfold_more:", key=f"gh_xall_{pid}", on_click=_expand, args=(pid, True), use_container_width=True)
    f4.button("Collapse all", icon=":material/unfold_less:", key=f"gh_call_{pid}", on_click=_expand, args=(pid, False), use_container_width=True)
    forced = st.session_state.get(f"gh_exp_{pid}")  # None: unresolved conversations open, resolved ones closed; True/False: all open / all closed
    st.caption(f'{n.get("unresolved", 0)} unresolved of {n.get("threads", 0)} conversation(s) · {n.get("needs_reply", 0)} need your reply · you are {me}')
    items = [x for x in data["timeline"] if not (only and (x["kind"] != "thread" or x["resolved"]))]
    for x in (reversed(items) if newest else items):
        if x["kind"] == "thread":
            _thread(pid, x, me, x["id"], (not x["resolved"]) if forced is None else forced)
        else:
            extra = (" " + _chip({"APPROVED": "Approved", "CHANGES_REQUESTED": "Changes requested"}.get(x["state"], x["state"].title()), "gh-approved" if x["state"] == "APPROVED" else "gh-changes" if x["state"] == "CHANGES_REQUESTED" else "") + " ") if x["kind"] == "review" else " commented · "
            with st.container(border=True):
                _meta(x, extra)
                _body(x["text"])
    with st.popover("Comment on this pull request", icon=":material/add_comment:"):
        body = st.text_area("Comment", key=f"gh_cb_{pid}", height=110, label_visibility="collapsed", placeholder="Leave a comment…")
        st.caption(f"This posts a comment on the pull request on GitHub as **{me}**.")
        if st.button("Post comment", type="primary", key=f"gh_cp_{pid}", disabled=not body.strip()):
            _post(pid, "/api/github/pull/comment", {"repo": pr["repo"], "number": pr["number"], "body": body}, "Comment posted")


def repositories(pid: str | None = None):
    st.markdown(STYLE, unsafe_allow_html=True)
    again = _bar(pid or "x", "My repositories")
    f1, f2, f3, _ = st.columns([3, 2, 2, 3], vertical_alignment="bottom")
    q = f1.text_input("Find a repository", key=f"gh_q_{pid}", placeholder="name contains ...")
    role = f2.selectbox("My role", ["Any", *ROLE_ORDER], key=f"gh_role_{pid}")
    archived = f3.toggle("Include archived", False, key=f"gh_arch_{pid}")
    data = _get("/api/github/repositories", include_archived=str(archived).lower(), **_plugin_param(pid), **_fresh(again))
    if data is None:
        return
    repos = [r for r in data["repositories"] if q.lower() in r["name"].lower() and (role == "Any" or r["role"] == role)]
    st.caption(f"{len(repos)} of {data['count']} repositories · signed in as {data['login']}" + (" · the list was cut at the limit" if data["truncated"] else ""))
    if not repos:
        st.info("No repository matches.")
        return
    cards = []
    for r in repos:
        chips = (_chip(r["role"] or "?", "gh-role") + (_chip("private", "gh-priv") if r["private"] else _chip("public"))
                 + (_chip("fork") if r["fork"] else "") + (_chip("archived", "gh-closed") if r["archived"] else ""))
        cards.append(f'<div class="gh-card"><div class="gh-head">{_link(r["url"], r["name"])}</div><div class="gh-sub">{chips} · last push {e(ago(r["pushed_at"]))}</div>'
                     + (f'<div class="gh-desc">{e(r["description"])}</div>' if r["description"] else "") + "</div>")
    st.markdown(f'<div class="gh-grid">{"".join(cards)}</div>', unsafe_allow_html=True)


def action_map(pid, state: str) -> dict[tuple[str, int], dict]:
    """(repo, number) -> what needs me, for my own open pull requests that review comments were given on. Empty when it cannot be found
    (the list itself must never fail because of it)."""
    if state != "open":
        return {}
    try:
        data = api.get("/api/github/reviews", scope="on_my_prs", state="open", days=30, max_prs=25, **_plugin_param(pid))
    except api.ApiError:
        return {}
    return {(r["repo"], r["number"]): r["action"] for r in data.get("results", []) if (r.get("action") or {}).get("required")}


def _pr_card(p: dict, action: dict | None = None) -> str:
    state = "merged" if p["state"] == "merged" else p["state"]
    chips = (_chip("Action required", "gh-action") if action else "") + _chip(state.title(), f"gh-{state}") + (_chip("Draft", "gh-draft") if p["draft"] else "") + "".join(_chip(r.replace("_", " "), "gh-role") for r in p["my_role"])
    return (f'<div class="gh-card"><div class="gh-head"><div><div class="gh-title">{_link(p["url"], p["title"] or "(no title)", "gh-name")}</div>'
            f'<div class="gh-sub">{e(p["repo"])}#{p["number"]} · opened by {e(p["author"] or "?")} · updated {e(ago(p["updated_at"]))} · {p["conversation_comments"]} comment(s)</div></div>'
            f'<div>{chips}</div></div>{_todo(action) if action else ""}</div>')


def pull_requests(pid: str | None = None):
    st.markdown(STYLE, unsafe_allow_html=True)
    again = _bar(pid or "x", "Pull requests")
    f1, f2, f3, f4 = st.columns([3, 2, 2, 2], vertical_alignment="bottom")
    rel = f1.selectbox("Show pull requests", list(RELATIONS), key=f"gh_rel_{pid}")
    state = f2.selectbox("State", list(STATES), key=f"gh_state_{pid}")
    limit = f3.selectbox("How many", [30, 60, 100], key=f"gh_limit_{pid}")
    only = f4.toggle("Only action required", False, key=f"gh_pronly_{pid}", help="Pull requests of mine where reviewers gave comments that still need me: changes requested, or new comments since my last reply or push.")
    data = _get("/api/github/pulls", relation=RELATIONS[rel], state=STATES[state], limit=limit, **_plugin_param(pid), **_fresh(again))
    if data is None:
        return
    todo = action_map(pid, STATES[state]) if RELATIONS[rel] in ("contributed", "authored") else {}
    prs = [p for p in data["pull_requests"] if not only or (p["repo"], p["number"]) in todo]  # the API already sorts them: newest activity first
    st.caption(f"{len(prs)} pull request(s) · newest activity first · signed in as {data['login']}")
    if not prs:
        st.info("No pull requests match.")
    if todo:
        st.warning(f"Action required on {len(todo)} of your pull request(s): reviewers gave comments that still need you. Open Review comments to read and answer them.", icon=":material/priority_high:")
    for p in prs:
        st.markdown(_pr_card(p, todo.get((p["repo"], p["number"]))), unsafe_allow_html=True)


def _feedback_item(f: dict) -> str:
    where = f' <span class="gh-where">{e(f["file"])}{":" + str(f["line"]) if f.get("line") else ""}</span>' if f.get("file") else ""
    kind = {"review": "review", "inline": "inline comment", "comment": "comment"}.get(f["kind"], f["kind"])
    state = ({"CHANGES_REQUESTED": _chip("Changes requested", "gh-changes"), "APPROVED": _chip("Approved", "gh-approved")}.get(f.get("state") or "", ""))
    return (f'<div class="gh-fb"><div class="gh-meta"><b>{e(f["by"] or "?")}</b>{e(kind)}{where} · {e(ago(f["at"]))} {state}</div>'
            f'<div class="gh-text">{_link(f["url"], f["text"], "gh-text") if f["text"] else "(no text)"}</div></div>')


def _todo(act: dict) -> str:
    """The red note on a pull request of mine that still needs me: who gave the review comments, and why it counts."""
    if not act.get("required"):
        return ""
    who = ", ".join(act.get("people") or []) or "your reviewers"
    why = " · ".join(act.get("reasons") or [])
    return f'<div class="gh-todo"><b>Action required:</b> review comments given by <b>{e(who)}</b>. Address them.' + (f"<br>{e(why)}" if why else "") + "</div>"


def review_comments(pid: str | None = None):
    st.markdown(STYLE, unsafe_allow_html=True)
    if st.session_state.get(f"gh_view_{pid}"):
        return conversation(pid, st.session_state[f"gh_view_{pid}"])
    again = _bar(pid or "x", "Review comments")
    f1, f2, f3, f4 = st.columns([4, 2, 2, 2], vertical_alignment="bottom")
    scope = f1.radio("Which comments", list(SCOPES), horizontal=True, key=f"gh_scope_{pid}")
    days = f2.selectbox("Period", list(DAYS), index=1, key=f"gh_days_{pid}")
    state = f3.selectbox("Pull requests", list(STATES), key=f"gh_rstate_{pid}")
    only = f4.toggle("Only action required", False, key=f"gh_only_{pid}", help="Pull requests of mine that still need me: changes requested, or new comments since my last reply or push.") if scope.startswith("Comments on my") else False
    data = _get("/api/github/reviews", scope=SCOPES[scope], state=STATES[state], days=DAYS[days], **_plugin_param(pid), **_fresh(again))
    if data is None:
        return
    res = [r for r in data["results"] if not only or (r.get("action") or {}).get("required")]
    todo = sum(1 for r in data["results"] if (r.get("action") or {}).get("required"))
    if todo:
        st.warning(f"Action required on {todo} of your pull request(s): reviewers asked for changes or commented since your last reply or push.", icon=":material/priority_high:")
    st.caption(f"{data['pull_requests_with_feedback']} of {data['pull_requests_checked']} pull request(s) have comments in the last {data['days']} days · newest first"
               + (f" · {data['could_not_read']} could not be read" if data["could_not_read"] else ""))
    if not res:
        st.info("No comments in this period.")
    for r in res:
        n = r["counts"]
        act = r.get("action") or {}
        tag = _chip("Action required", "gh-action") if act.get("required") else ""
        head = (f'<div class="gh-title">{_link(r["url"], r["title"] or "(no title)", "gh-name")}</div>'
                f'<div class="gh-sub">{e(r["repo"])}#{r["number"]} · opened by {e(r["author"] or "?")} · {n.get("reviews", 0)} review(s), '
                f'{n.get("inline", 0)} inline, {n.get("comments", 0)} comment(s)</div>')
        with st.container(border=True):  # one box: the header row, then the red note and the comments across the full width
            with st.container(key=f"ghhdr_{r['repo']}_{r['number']}"):  # title on the left; the tag and the button side by side at the right edge
                cols = st.columns([1, 1, 1] if tag else [1, 1], vertical_alignment="center")
                cols[0].markdown(head, unsafe_allow_html=True)
                if tag:
                    cols[1].markdown(f'<div class="gh-right">{tag}</div>', unsafe_allow_html=True)
                with cols[-1].container(key=f"ghopen_{r['repo']}_{r['number']}"):  # styled to the height of the tag next to it
                    _open(pid, r["repo"], r["number"], "rv")
            st.markdown(f'{_todo(act)}{"".join(_feedback_item(f) for f in r["feedback"])}', unsafe_allow_html=True)
    if data.get("note"):
        st.caption(data["note"])
