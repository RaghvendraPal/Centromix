import hashlib
import html
import math
import time
from datetime import datetime, timedelta, timezone
from datetime import time as dtime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from core import api_client as api
from core import notify
from core import tz as tzmod


def _guard(fn):
    """Run a page body; turn backend 409 (not connected) into a helpful hint."""
    try:
        fn()
    except api.ApiError as e:
        if e.status == 409:
            st.warning(f"Webex is not ready: {e.detail}. Open **Admin → Integrations** to sign in / configure.")
        elif e.status in (502, 503):  # Webex slow or paused: not our error, and trying again is the answer
            st.warning(f"{e.detail}")
        else:
            st.error(e.detail)


PAGE_SIZES = (25, 50, 100)  # messages per page
SPACES_PER_PAGE = 50  # the list always loads 50 spaces at a time
from core.text import MAX_CHARS, plain  # noqa: E402,F401  (shared: untrusted text is shown as written)


def _tz() -> ZoneInfo:
    return tzmod.zone()  # the time zone chosen in the Meetings page or My account, else the browser's


def _when(iso: str) -> str:
    try:
        d = datetime.fromisoformat((iso or "").replace("Z", "+00:00")).astimezone(_tz())
    except ValueError:
        return (iso or "")[:16]
    return d.strftime("%b %d, %H:%M" if d.year == datetime.now(_tz()).year else "%b %d %Y, %H:%M")


def _spaces_table(q: str) -> None:
    if st.session_state.get("sp_q_seen") != q:  # a new search always starts on page 1
        st.session_state["sp_q_seen"], st.session_state["sp_page"] = q, 0
    page = st.session_state.get("sp_page", 0)
    data, headers = api.get_page("/api/webex/spaces", q=q, limit=SPACES_PER_PAGE, offset=page * SPACES_PER_PAGE)
    total = int(headers.get("x-total-count", len(data)))
    pages = max(1, math.ceil(total / SPACES_PER_PAGE))
    if page >= pages:  # the list got shorter (spaces left, or a search narrowed it): go to the last page
        st.session_state["sp_page"] = pages - 1
        st.rerun()
    st.caption(f"{total} spaces · {SPACES_PER_PAGE} per page · most recent first")
    prev, info, nxt = st.columns([1, 1.2, 1], vertical_alignment="center")
    if prev.button("Previous", icon=":material/chevron_left:", disabled=page == 0, key="sp_prev", use_container_width=True):
        st.session_state["sp_page"] = page - 1
        st.rerun()
    info.caption(f"Page {page + 1} of {pages}")
    if nxt.button("Next", icon=":material/chevron_right:", icon_position="right", disabled=page + 1 >= pages, key="sp_next",
                  use_container_width=True):
        st.session_state["sp_page"] = page + 1
        st.rerun()
    if not data:
        st.info("No spaces match your search.")
        return
    df = pd.DataFrame({
        "Title": [s["title"] for s in data],
        "Last activity": pd.to_datetime([s["lastActivity"] for s in data], utc=True, errors="coerce").tz_convert(_tz()),
    })
    event = st.dataframe(
        df, hide_index=True, height=560, width="stretch", on_select="rerun", selection_mode="single-row",
        key=f"sp_tbl_{q}_{page}",  # a new search or page resets the table selection (row numbers would no longer match)
        column_config={"Title": st.column_config.TextColumn(width="large"),
                       "Last activity": st.column_config.DatetimeColumn(format="MMM D, YYYY HH:mm", width="small")})
    if event.selection.rows:
        st.session_state["sp_sel"] = data[event.selection.rows[0]]  # stays open while you page through the list


def _controls(where: str, state: dict, page: list, has_older: bool, sid: str) -> None:
    newer, info, older, refresh = st.columns([1.2, 2, 1.2, 1.2], vertical_alignment="center")
    if newer.button("Newer", icon=":material/chevron_left:", disabled=state["i"] == 0, key=f"sp_newer_{where}"):
        state["i"] -= 1
        st.rerun()
    info.caption(f"Page {state['i'] + 1} · {len(page)} messages")
    if older.button("Older", icon=":material/chevron_right:", icon_position="right", disabled=not has_older,
                    key=f"sp_older_{where}"):
        cursor = page[0]["created"]  # the oldest message on this page is where the next, older, page starts
        state["cursors"] = state["cursors"][: state["i"] + 1] + [cursor]
        state["i"] += 1
        st.rerun()
    if refresh.button("Refresh", icon=":material/refresh:", key=f"sp_refresh_{where}"):
        state.update(cursors=[None], i=0)
        st.session_state[f"sp_fresh_{sid}"] = True
        st.rerun()


def _message(m: dict) -> None:
    with st.chat_message("user", avatar=":material/person:"):
        st.markdown(f"**{plain(m.get('personEmail') or 'unknown')}** · {_when(m.get('created', ''))}")
        st.markdown(plain(m["text"]) if (m.get("text") or "").strip()
                    else "*(no text: this message may contain files or cards)*")


def _timeline(page: list, sid: str) -> None:
    """Messages in reading order. A message with replies is shown as a thread: the message in a bubble with its
    replies indented below it. Replies whose parent is on an older page form a thread headed 'Earlier message'."""
    on_page = {m["id"] for m in page}
    replies: dict[str, list] = {}
    for m in page:
        if m.get("parentId"):
            replies.setdefault(m["parentId"], []).append(m)
    done = set()
    for m in page:
        pid = m.get("parentId")
        if not pid:
            if m["id"] in replies:
                _thread(sid, m["id"], m, replies[m["id"]])
            else:
                _message(m)
        elif pid not in on_page and pid not in done:
            done.add(pid)
            _thread(sid, pid, None, replies[pid])


def _who(m: dict) -> str:
    return f"**{plain(m.get('personEmail') or 'unknown')}** · {_when(m.get('created', ''))}"


def _body(m: dict) -> str:
    return plain(m["text"]) if (m.get("text") or "").strip() else "*(no text: this message may contain files or cards)*"


def _send_reply(sid: str, parent_id: str, text: str) -> bool:
    try:
        api.post(f"/api/webex/spaces/{sid}/messages", {"text": text, "confirm": True, "parent_id": parent_id})
    except api.ApiError as e:
        st.error(e.detail)
        return False
    st.session_state[f"sp_tfresh_{parent_id}"] = True
    st.session_state[f"sp_fresh_{sid}"] = True
    return True


def _thread(sid: str, pid: str, parent: dict | None, reps: list) -> None:
    """The message, its replies indented under a left bar, then Reply / Collapse / Full thread."""
    tag = hashlib.md5(pid.encode(), usedforsecurity=False).hexdigest()[:10]
    collapsed = st.session_state.setdefault(f"sp_col_{pid}", len(reps) > 3)  # long threads start folded
    with st.container(key=f"thread-{tag}"):
        with st.container(key=f"thparent-{tag}"):
            if parent:
                st.markdown(_who(parent))
                st.markdown(_body(parent))
            else:
                st.markdown("*Earlier message (not on this page)*")
        if collapsed:
            st.caption(f"{len(reps)} {'reply' if len(reps) == 1 else 'replies'} hidden")
        else:
            for r in reps:
                with st.container(key=f"threply-{tag}-{r['id'][-8:]}"):
                    icon, text = st.columns([0.05, 0.95], vertical_alignment="top")
                    icon.markdown(":material/account_circle:")
                    with text:
                        st.markdown(_who(r))
                        st.markdown(_body(r))
        reply, fold, full, _ = st.columns([1, 1.25, 1.35, 5], vertical_alignment="center")
        if reply.button("Reply", icon=":material/reply:", key=f"sp_reply_{pid}"):
            st.session_state[f"sp_rep_{pid}"] = not st.session_state.get(f"sp_rep_{pid}", False)
            st.rerun()
        if fold.button("Expand" if collapsed else "Collapse", icon=":material/visibility:" if collapsed else ":material/visibility_off:",
                       key=f"sp_fold_{pid}"):
            st.session_state[f"sp_col_{pid}"] = not collapsed
            st.rerun()
        if full.button("Full thread", icon=":material/forum:", key=f"sp_open_{pid}"):
            st.session_state["sp_thread"] = (sid, pid)
            st.rerun()
        if st.session_state.get(f"sp_rep_{pid}"):
            text = st.text_area("Reply in this thread", key=f"sp_itxt_{pid}")
            ok = st.checkbox("I confirm sending this reply as me", key=f"sp_iok_{pid}")
            if st.button("Send reply", disabled=not (text and ok), key=f"sp_isend_{pid}") and _send_reply(sid, pid, text):
                st.session_state[f"sp_rep_{pid}"] = False
                notify.success("Reply sent", rerun=True)


def _thread_panel(sid: str, parent_id: str) -> None:
    """The whole thread (parent + every reply), loaded only when asked for, with a box to reply in it."""
    with st.container(border=True):
        head, close = st.columns([4, 1], vertical_alignment="center")
        head.markdown("**Thread**")
        if close.button("Close", icon=":material/close:", key="sp_thread_close"):
            st.session_state.pop("sp_thread", None)
            st.rerun()
        params = {"fresh": "true"} if st.session_state.pop(f"sp_tfresh_{parent_id}", False) else {}
        try:
            t = api.get(f"/api/webex/spaces/{sid}/threads/{parent_id}", **params)
        except api.ApiError as e:
            st.error(e.detail)
            return
        _message(t["parent"])
        if not t["replies"]:
            st.caption("No replies yet.")
        for r in t["replies"]:
            _message(r)
        if t.get("truncated"):
            st.caption("Showing the first 100 replies.")
        text = st.text_area("Reply in this thread", key=f"sp_ttxt_{parent_id}")
        ok = st.checkbox("I confirm sending this reply as me", key=f"sp_tok_{parent_id}")
        if st.button("Send reply", disabled=not (text and ok), key=f"sp_tsend_{parent_id}") and _send_reply(sid, parent_id, text):
            notify.success("Reply sent", rerun=True)


def _chat(space: dict) -> None:
    sid = space["id"]
    head, size_col = st.columns([3, 1], vertical_alignment="bottom")
    head.subheader(space["title"])
    head.caption({"group": "Group space", "direct": "Direct message"}.get(space.get("type"), space.get("type") or ""))
    size = size_col.selectbox("Messages per page", PAGE_SIZES, key="sp_size")
    state = st.session_state.setdefault(f"sp_pg_{sid}_{size}", {"cursors": [None], "i": 0})
    cursor = state["cursors"][state["i"]]
    params = {"limit": size + 1}  # one extra tells us whether an older page exists
    if cursor:
        params["before"] = cursor
    if st.session_state.pop(f"sp_fresh_{sid}", False):
        params["fresh"] = "true"
    raw = api.get(f"/api/webex/spaces/{sid}/messages", **params)  # oldest to newest
    has_older = len(raw) > size
    page = raw[1:] if has_older else raw  # the extra one is the oldest

    sel = st.session_state.get("sp_thread")
    if sel and sel[0] == sid:
        _thread_panel(sid, sel[1])
    _controls("top", state, page, has_older, sid)
    with st.container(height=520, border=True):
        if not page:
            st.info("No messages in this space yet.")
        _timeline(page, sid)
    _controls("bottom", state, page, has_older, sid)

    with st.expander("Send a message (write action)"):
        text = st.text_area("Message", key=f"sp_txt_{sid}")
        ok = st.checkbox("I confirm sending this message as me", key=f"sp_ok_{sid}")
        if st.button("Send", disabled=not (text and ok), key=f"sp_send_{sid}"):
            api.post(f"/api/webex/spaces/{sid}/messages", {"text": text, "confirm": True})
            state.update(cursors=[None], i=0)
            st.session_state[f"sp_fresh_{sid}"] = True
            notify.success("Message sent", rerun=True)


def spaces():
    st.title("Webex · Spaces")

    # This page uses the full width: a narrow list on the left, everything else for the messages.
    st.markdown(
        "<style>.block-container{max-width:none !important;}"
        # threads: the message as usual, replies indented under a left bar (no background)
        '[class*="st-key-threply-"]{border-left:4px solid #C8C8C8;margin:.5rem 0 .25rem 1.4rem;padding-left:.8rem;}'
        '[class*="st-key-thread-"]{margin-bottom:.6rem;}'
        "</style>", unsafe_allow_html=True)

    def body():
        left, right = st.columns([1.15, 3], gap="medium")
        with left:
            q = st.text_input("Search spaces", placeholder="Search by title", label_visibility="collapsed", key="sp_q")
            _spaces_table(q)
        with right:
            if space := st.session_state.get("sp_sel"):
                _chat(space)
            else:
                st.info("Select a space on the left to read its messages.")

    _guard(body)


MENTION_PERIODS = {"1 Day": 24, "3 Days": 72, "7 Days": 168, "Date range": None}
MENTION_FRESH = 120  # seconds a result is reused, so clicking around the page does not search again
MENTION_STYLE = """<style>
.block-container{max-width:none !important;padding-left:1.5rem !important;padding-right:1.5rem !important}
.mx-card{border:1px solid #D5DEEA;border-radius:8px;background:#fff;box-shadow:0 1px 3px rgba(20,35,58,.07);margin-bottom:.9rem;overflow:hidden}
.mx-head{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:.75rem 1.1rem;background:#F6F8FC;border-bottom:1px solid #E3E9F2}
.mx-space{font-size:1.02rem;font-weight:700;color:#14233A}
.mx-count{display:inline-block;margin-left:.6rem;padding:.05rem .6rem;border-radius:999px;background:#E3EEFB;color:#0B3D91;font-size:.74rem;font-weight:700}
.mx-latest{font-size:.78rem;color:#6B7B90;white-space:nowrap}
.mx-msg{display:flex;gap:.8rem;padding:.7rem 1.1rem;border-bottom:1px solid #EEF2F7}
.mx-msg:last-child{border-bottom:0}
.mx-avatar{width:32px;height:32px;border-radius:50%;background:#5B6B7F;color:#fff;font-size:.74rem;font-weight:700;display:flex;align-items:center;justify-content:center;flex:none}
.mx-meta{font-size:.8rem;color:#6B7B90;margin-bottom:.15rem}.mx-meta b{color:#1F2D3D;margin-right:.5rem}
.mx-text{font-size:.9rem;line-height:1.5;color:#1F2D3D;white-space:pre-wrap;word-break:break-word}
.mx-msg details{margin-top:.3rem}.mx-msg summary{cursor:pointer;font-size:.78rem;font-weight:600;color:#0B3D91}
</style>"""


def _initials(email: str) -> str:
    parts = [p for p in (email or "").split("@")[0].replace(".", " ").replace("_", " ").split() if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


def _mention_card(g: dict) -> str:
    """One space as a card: its name, how many mentions, the latest date, then each message that mentions the user. All text escaped."""
    e = html.escape
    msgs = list(reversed(g["messages"]))  # newest first
    rows = []
    for m in msgs:
        text = (m.get("text") or "(no text: file or card)")[:MAX_CHARS]
        short = text if len(text) <= 600 else text[:600].rstrip() + "…"
        more = f"<details><summary>Show full message</summary><div class=\"mx-text\">{e(text)}</div></details>" if short != text else ""
        who = m.get("personEmail") or "unknown"
        rows.append(f'<div class="mx-msg"><div class="mx-avatar">{e(_initials(who))}</div><div><div class="mx-meta"><b>{e(who)}</b>{e(_when(m["created"]))}</div>'
                    f'<div class="mx-text">{e(short)}</div>{more}</div></div>')
    n = len(msgs)
    return (f'<div class="mx-card"><div class="mx-head"><div><span class="mx-space">{e(g["space"]["title"])}</span>'
            f'<span class="mx-count">{n} mention{"s" if n != 1 else ""}</span></div><div class="mx-latest">Latest {e(_when(msgs[0]["created"]))}</div></div>{"".join(rows)}</div>')


def _mentions_data(params: dict, force: bool) -> tuple[list, dict]:
    cache = st.session_state.setdefault("mn_cache", {})
    key = tuple(sorted(params.items()))
    hit = cache.get(key)
    if hit and not force and time.time() - hit[0] < MENTION_FRESH:
        return hit[1], hit[2]
    with st.spinner("Searching your recent spaces for mentions…"):
        data, headers = api.get_page("/api/webex/mentions", **params)
    cache[key] = (time.time(), data, headers)
    return data, headers


def _day_bounds(first, last) -> tuple[str, str]:
    """A range of dates (in the browser's time zone) as the UTC start and end the API takes: from 00:00 of the first day to the end of the last."""
    tz = _tz()
    start = datetime.combine(first, dtime.min, tzinfo=tz)
    end = datetime.combine(last, dtime(23, 59, 59), tzinfo=tz)
    f = "%Y-%m-%dT%H:%M:%SZ"
    return start.astimezone(timezone.utc).strftime(f), end.astimezone(timezone.utc).strftime(f)


def mentions():
    st.markdown(MENTION_STYLE, unsafe_allow_html=True)
    st.title("Webex · Mentions")
    pick, refresh = st.columns([6, 1.2], vertical_alignment="center")
    period = pick.segmented_control("Period", list(MENTION_PERIODS), default="1 Day", key="mn_period", label_visibility="collapsed") or "1 Day"
    again = refresh.button("Refresh", icon=":material/refresh:", key="mn_refresh", use_container_width=True)
    params: dict = {"max_spaces": 10}
    if period == "Date range":
        today = datetime.now(_tz()).date()
        st.session_state.setdefault("mn_range", (today - timedelta(days=1), today))
        chosen = st.date_input("Dates", key="mn_range", max_value=today, min_value=today - timedelta(days=31), format="YYYY-MM-DD",
                               help="From the first day to the end of the last day, up to 31 days back.")
        if not (isinstance(chosen, (tuple, list)) and len(chosen) == 2):
            st.info("Pick the first and the last day of the range.")
            return
        params["start"], params["end"] = _day_bounds(*chosen)
        params["max_spaces"] = 20
        label = f"{chosen[0]:%b %d} – {chosen[1]:%b %d}" if chosen[0] != chosen[1] else f"{chosen[0]:%b %d}"
    else:
        params["hours"] = MENTION_PERIODS[period]
        params["max_spaces"] = 10 if params["hours"] <= 24 else 15 if params["hours"] <= 72 else 20
        label = f"last {period.lower()}" if period != "1 Day" else "last 24 hours"

    def body():
        data, headers = _mentions_data(params, again)
        checked, failed = int(headers.get("x-checked-spaces", 0)), int(headers.get("x-failed-spaces", 0))
        total = sum(len(g["messages"]) for g in data)
        st.caption(f"{total} mention{'s' if total != 1 else ''} in {len(data)} space{'s' if len(data) != 1 else ''} · searched the {checked} most recently "
                   f"active group spaces · {label} · newest first")
        if failed:
            st.warning(f"{failed} space{'s' if failed != 1 else ''} could not be read in time (Webex was busy). Click Refresh to try again.")
        if not data:
            st.info("Nobody has mentioned you in this period.")
        for g in data:  # the space with the newest mention first
            st.markdown(_mention_card(g), unsafe_allow_html=True)

    _guard(body)


def summaries():
    st.title("Webex · Summaries")

    def body():
        if st.button("Summarize new messages", type="primary"):
            with st.spinner("Summarizing..."):
                res = api.post("/api/webex/summaries", {}, timeout=300)
            if not res:
                st.info("Nothing new.")
        for s in api.get("/api/webex/summaries"):
            flag = "" if s["mentions_me"] else ""
            with st.expander(f"{flag}{s['space_title']} · {s['msg_count']} msgs · {s['created_at'][:16]}"):
                st.markdown(s["summary"])

    _guard(body)
