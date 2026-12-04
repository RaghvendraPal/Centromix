"""Webex Meetings: the meetings you are part of. Upcoming ones are cards on the right; the ones that already happened are a vertical
list on the left, and opening one shows its participants and (on request) the AI summary. Everything from Webex is shown as text."""
import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import streamlit as st

from core import api_client as api
from core import tz as tzmod

UP_WINDOWS = {"7 days": 7, "14 days": 14, "30 days": 30}
PAST_WINDOWS = {"7 days": 7, "30 days": 30, "60 days": 60}
SHOWN_PEOPLE = 12  # participants shown as chips before "Show all"

STYLE = """<style>
.block-container{max-width:none !important;padding-left:1.5rem !important;padding-right:1.5rem !important}
.mt-card{border:1px solid #D5DEEA;border-radius:8px;background:#fff;box-shadow:0 1px 3px rgba(20,35,58,.07);margin-bottom:.9rem;overflow:hidden}
.mt-head{display:flex;justify-content:space-between;align-items:flex-start;gap:1rem;padding:.8rem 1.1rem;background:#F6F8FC;border-bottom:1px solid #E3E9F2}
.mt-when{font-size:.78rem;font-weight:700;letter-spacing:.04em;text-transform:uppercase;color:#0B3D91;margin-bottom:.15rem}
.mt-title{font-size:1.08rem;font-weight:600;color:#14233A;line-height:1.35}
.mt-side{display:flex;align-items:center;gap:.6rem;flex:none}
.mt-chip{display:inline-block;padding:.1rem .6rem;border-radius:6px;font-size:.74rem;font-weight:700;background:#E3EEFB;color:#0B3D91;border:1px solid #C3D8F3}
.mt-chip.live{background:#DCF5E3;color:#15803D;border-color:#B6E6C5}.mt-chip.ended{background:#EEF1F5;color:#475569;border-color:#D9E0E9}
.mt-join{display:inline-block;padding:.3rem .8rem;border-radius:6px;background:#0B3D91;color:#fff !important;font-size:.8rem;font-weight:600;text-decoration:none !important;white-space:nowrap}
.mt-join:hover{background:#082d6c}
.mt-facts{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:.7rem 1.2rem;padding:.8rem 1.1rem .4rem}
.mt-fl{display:block;font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#7B8AA0;margin-bottom:.15rem}
.mt-fv{display:block;font-size:.88rem;color:#1F2D3D}
.mt-body{display:grid;grid-template-columns:1fr 1.4fr;gap:.9rem;padding:.4rem 1.1rem 1rem}
@media (max-width:900px){.mt-body{grid-template-columns:1fr}}
.mt-panel{border:1px solid #E3E9F2;border-radius:6px;background:#FBFCFE;padding:.7rem .85rem;min-height:4.5rem}
.mt-plabel{font-size:.68rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#5B6B7F;margin-bottom:.45rem}
.mt-text{font-size:.88rem;line-height:1.55;color:#1F2D3D;white-space:pre-wrap;word-break:break-word}
.mt-muted{color:#9AA7B8}
.mt-person{display:inline-block;padding:.12rem .6rem;border-radius:999px;background:#EEF1F5;color:#334155;font-size:.78rem;margin:0 .35rem .3rem 0;border:1px solid #DDE3EC}
.mt-person i{font-style:normal;color:#0B3D91;font-weight:700;margin-left:.35rem;font-size:.68rem;text-transform:uppercase}
.mt-panel details{margin-top:.4rem}.mt-panel summary{cursor:pointer;font-size:.78rem;font-weight:600;color:#0B3D91}
.mt-day{font-size:.8rem;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#5B6B7F;margin:1rem 0 .5rem}
.mt-past{padding:.55rem .7rem .15rem;border:1px solid #E3E9F2;border-radius:6px;background:#fff;margin-bottom:.4rem}
.mt-past.sel{border-color:#0B3D91;background:#F2F7FE}
.mt-past b{font-size:.88rem;color:#14233A}.mt-psub{font-size:.76rem;color:#6B7B90}
.st-key-mt_left{border:1px solid #E3E9F2;border-radius:10px;background:#F9FAFD;padding:.7rem .7rem .3rem;max-height:calc(100vh - 210px);overflow-y:auto;position:sticky;top:4rem}
.st-key-mt_left [data-testid="stMarkdownContainer"]{margin-bottom:0 !important}
.st-key-mt_left .stButton button{min-height:1.8rem;padding:0 .6rem;font-size:.78rem}
.mt-notes{max-height:360px;overflow-y:auto;border:1px solid #E3E9F2;border-radius:6px;background:#fff;padding:.7rem .85rem}
</style>"""


def _tz() -> ZoneInfo:
    return tzmod.zone()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def dt(iso: str) -> datetime | None:
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(_tz())
    except ValueError:
        return None


def duration(minutes: int) -> str:
    if minutes <= 0:
        return "—"
    h, m = divmod(minutes, 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def day_label(d: datetime) -> str:
    today = _now().astimezone(_tz()).date()
    diff = (d.date() - today).days
    return "Today" if diff == 0 else "Tomorrow" if diff == 1 else d.strftime("%A, %b %d")


def starts_in(d: datetime) -> str:
    mins = int((d - _now().astimezone(_tz())).total_seconds() // 60)
    if mins <= -1:
        return "started"
    return "now" if mins < 1 else f"in {mins} min" if mins < 90 else f"in {mins // 60} h" if mins < 2880 else f"in {mins // 1440} days"


def _people(people: list, limit: int = SHOWN_PEOPLE) -> str:
    e = html.escape
    chip = lambda p: f'<span class="mt-person">{e(p["name"] or p["email"] or "unknown")}' + (f'<i>{e(p["role"])}</i>' if p["role"] and p["role"] not in ("attendee",) else "") + "</span>"  # noqa: E731
    if not people:
        return '<span class="mt-muted">No participants listed.</span>'
    shown, rest = people[:limit], people[limit:]
    more = f'<details><summary>Show all {len(people)}</summary><div style="margin-top:.4rem">{"".join(chip(p) for p in rest)}</div></details>' if rest else ""
    return "".join(chip(p) for p in shown) + more


def _fact(label: str, value: str) -> str:
    return f'<div><span class="mt-fl">{html.escape(label)}</span><span class="mt-fv">{value}</span></div>'


def _upcoming_card(m: dict) -> str:
    e = html.escape
    s, f = dt(m["start"]), dt(m["end"])
    zone = tzmod.label(s) if s else ""
    span = f'{s:%H:%M} – {f:%H:%M} {zone}' if s and f else (f"{s:%H:%M} {zone}" if s else "")
    live = m["state"] in ("inProgress", "active", "lobby", "ready")
    chip = '<span class="mt-chip live">In progress</span>' if live else '<span class="mt-chip">Scheduled</span>'
    host = m.get("host") or {}
    agenda = (m.get("agenda") or "").strip()
    return (
        f'<div class="mt-card"><div class="mt-head"><div><div class="mt-when">{e(day_label(s) if s else "")} · {e(span)} · {e(starts_in(s) if s else "")}</div>'
        f'<div class="mt-title">{e(m["title"] or "(no title)")}</div></div><div class="mt-side">{chip}'
        + (f'<a class="mt-join" href="{e(m["link"])}" target="_blank" rel="noopener noreferrer">Join ↗</a>' if m["link"].startswith("http") else "")
        + '</div></div><div class="mt-facts">'
        + _fact("Start", e(f'{s:%a %b %d, %H:%M} {zone}') if s else "—") + _fact("Duration", e(duration(m["duration_minutes"])))
        + _fact("Host", e(host.get("name") or "—")) + _fact("Participants", str(m["participant_count"] or "—"))
        + (_fact("Meeting number", e(m["number"])) if m["number"] else "")
        + '</div><div class="mt-body">'
        + f'<div class="mt-panel"><div class="mt-plabel">Agenda</div>'
        + (f'<div class="mt-text">{e(agenda)}</div>' if agenda else '<div class="mt-text mt-muted">No agenda was provided for this meeting.</div>') + "</div>"
        + f'<div class="mt-panel"><div class="mt-plabel">Participants ({m["participant_count"]})</div>{_people(m["participants"])}</div></div></div>')


def _select(meeting: dict | None) -> None:
    st.session_state["mt_sel"] = meeting
    st.session_state.pop("mt_summary", None)


def _past_panel(window: int, fresh: bool) -> None:
    with st.container(key="mt_left"):
        st.markdown('<div class="mt-plabel">Past meetings</div>', unsafe_allow_html=True)
        choice = st.segmented_control("Range", list(PAST_WINDOWS), default="30 days", key="mt_past_range", label_visibility="collapsed") or "30 days"
        try:
            with st.spinner("Loading past meetings…"):
                data = api.get("/api/meetings/past", days=PAST_WINDOWS[choice], **({"fresh": "true"} if fresh else {}))
        except api.ApiError as e:
            st.warning(e.detail) if e.status in (409, 502) else st.error(e.detail)
            return
        meetings = data["meetings"]
        st.caption(f"{len(meetings)} meeting{'s' if len(meetings) != 1 else ''} · newest first")
        sel = (st.session_state.get("mt_sel") or {}).get("id")
        if not meetings:
            st.info("No past meetings in this range.")
        for i, m in enumerate(meetings):
            s = dt(m["start"])
            when = f"{s:%b %d, %H:%M} {tzmod.label(s)}" if s else ""
            e = html.escape
            st.markdown(f'<div class="mt-past{" sel" if m["id"] == sel else ""}"><b>{e(m["title"] or "(no title)")}</b><div class="mt-psub">{e(when)} · {e(duration(m["duration_minutes"]))}'
                        f'{" · " + e(m["host"]["name"]) if m.get("host") else ""}</div></div>', unsafe_allow_html=True)
            st.button("Details", key=f"mt_view_{i}", type="tertiary", on_click=_select, args=(m,))


def _past_detail(m: dict) -> None:
    e = html.escape
    s, f = dt(m["start"]), dt(m["end"])
    host = m.get("host") or {}
    with st.container(key="mt_detail"):
        head, close = st.columns([8, 1.2], vertical_alignment="center")
        head.markdown(f'<div class="mt-card" style="margin-bottom:0"><div class="mt-head"><div><div class="mt-when">Past meeting · {e(s.strftime("%A, %b %d, %H:%M") if s else "")}'
                      f'{" – " + f"{f:%H:%M}" if f else ""} {e(tzmod.label(s) if s else "")}</div><div class="mt-title">{e(m["title"] or "(no title)")}</div></div><div class="mt-side">'
                      f'<span class="mt-chip ended">Ended</span></div></div><div class="mt-facts">' + _fact("Duration", e(duration(m["duration_minutes"])))
                      + _fact("Host", e(host.get("name") or "—")) + "</div></div>", unsafe_allow_html=True)
        if close.button("Close", icon=":material/close:", key="mt_close", use_container_width=True):
            _select(None)
            st.rerun()
        try:
            with st.spinner("Loading participants…"):
                ppl = api.get(f"/api/meetings/{m['id']}/participants")
            people = [{**p, "role": p["role"]} for p in ppl["participants"]]
            st.markdown(f'<div class="mt-panel" style="margin:.5rem 0"><div class="mt-plabel">Who took part ({ppl["total"]})</div>{_people(people, 20)}</div>', unsafe_allow_html=True)
        except api.ApiError as err:
            st.warning(f"Participants could not be loaded: {err.detail}")
        sums = st.session_state.setdefault("mt_summary", {})
        if m["id"] not in sums:
            if st.button("Show AI summary", key="mt_sum_btn", icon=":material/auto_awesome:"):
                try:
                    with st.spinner("Asking Webex for the summary…"):
                        sums[m["id"]] = api.get(f"/api/meetings/{m['id']}/summary")
                except api.ApiError as err:
                    st.warning(f"The summary could not be loaded: {err.detail}")
                    return
                st.rerun()
        else:
            sm = sums[m["id"]]
            if not sm["available"]:
                st.info(sm["message"])
            else:
                items = "".join(f"<li>{e(a)}</li>" for a in sm["action_items"])
                st.markdown(f'<div class="mt-panel"><div class="mt-plabel">AI summary</div><div class="mt-notes"><div class="mt-text">{e(sm["notes"])}</div></div>'
                            + (f'<div class="mt-plabel" style="margin-top:.7rem">Action items</div><ul class="mt-text" style="margin:0;padding-left:1.1rem">{items}</ul>' if items else "") + "</div>",
                            unsafe_allow_html=True)


def meetings() -> None:
    st.markdown(STYLE, unsafe_allow_html=True)
    title, win, refresh = st.columns([5, 3, 1.3], vertical_alignment="center")
    title.title("Webex Meetings")
    up = win.segmented_control("Upcoming", list(UP_WINDOWS), default="14 days", key="mt_up_range", label_visibility="collapsed", help="How far ahead to look") or "14 days"
    again = refresh.button("Refresh", icon=":material/refresh:", key="mt_refresh", use_container_width=True)
    left, right = st.columns([1, 2.6], gap="medium")
    with left:
        _past_panel(0, again)
    with right:
        if st.session_state.get("mt_sel"):
            _past_detail(st.session_state["mt_sel"])
        st.markdown('<div class="mt-plabel" style="margin-top:.4rem">Upcoming meetings</div>', unsafe_allow_html=True)
        try:
            with st.spinner("Loading your upcoming meetings…"):
                data = api.get("/api/meetings/upcoming", days=UP_WINDOWS[up], **({"fresh": "true"} if again else {}))
        except api.ApiError as e:
            (st.warning if e.status in (409, 502) else st.error)(e.detail)
            return
        items = data["meetings"]
        st.caption(f"{len(items)} meeting{'s' if len(items) != 1 else ''} in the next {up} · soonest first")
        for w in data.get("warnings", []):
            st.warning(w)
        if not items:
            st.info("You have no upcoming meetings in this period.")
        last = ""
        for m in items:
            s = dt(m["start"])
            label = day_label(s) if s else ""
            if label != last:
                st.markdown(f'<div class="mt-day">{html.escape(label)}</div>', unsafe_allow_html=True)
                last = label
            st.markdown(_upcoming_card(m), unsafe_allow_html=True)
