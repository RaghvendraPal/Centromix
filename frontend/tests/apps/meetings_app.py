"""Test harness page: the real Webex Meetings page with the backend replaced by an in-memory fake."""
import sys
from datetime import datetime, timezone

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from integrations.webex_meetings import pages

P = lambda n, e="", role="": {"name": n, "email": e, "role": role, "joined": ""}  # noqa: E731
HOST = {"name": "Dana", "email": "dana@x.com", "role": "host", "joined": ""}
M = lambda i, title, start, end, mins, ppl=(), **kw: {"id": i, "title": title, "start": start, "end": end, "duration_minutes": mins, "state": "scheduled", "timezone": "UTC",  # noqa: E731
                                                       "host": HOST, "link": f"https://webex.example/j/{i}", "number": "111", "series_id": "S", "agenda": "", "participants": list(ppl),
                                                       "participant_count": len(ppl), **kw}
MANY = [P(f"Person {n}", f"p{n}@x.com", "co-host" if n == 1 else "panelist" if n == 2 else "") for n in range(1, 15)]
UPCOMING = [M("U1", "1:1 sync", "2026-10-10T15:00:00Z", "2026-10-10T15:30:00Z", 30, [P("Alex", "alex@x.com")]),
            M("U2", "Sprint planning", "2026-10-11T09:00:00Z", "2026-10-11T10:30:00Z", 90, MANY, agenda="1. Review\n2. Plan"),
            M("U3", "<script>alert(1)</script> Kickoff", "2026-10-11T13:00:00Z", "2026-10-11T14:00:00Z", 60, [], state="inProgress", number="")]
PAST = [M("P1", "Design review", "2026-10-09T10:00:00Z", "2026-10-09T11:00:00Z", 60, state="ended"), M("P2", "Retro", "2026-10-08T14:00:00Z", "2026-10-08T14:45:00Z", 45, state="ended")]
SUMMARIES = {"P1": {"available": True, "notes": "We agreed on <b>the layout</b>.", "action_items": ["Alex: update the mockups"], "message": ""},
             "P2": {"available": False, "notes": "", "action_items": [], "message": "Webex has no AI summary for this meeting."}}
log = st.session_state.setdefault("calls", [])


def fake_get(path, **p):
    log.append(("GET", path, dict(p)))
    fail = st.session_state.get("fail")
    if fail:
        raise api.ApiError(*fail)
    if path == "/api/meetings/upcoming":
        return {"meetings": st.session_state.get("upcoming", UPCOMING), "partial": False, "warnings": st.session_state.get("warnings", [])}
    if path == "/api/meetings/past":
        return {"meetings": st.session_state.get("past", PAST), "partial": False, "warnings": []}
    if path.endswith("/participants"):
        if st.session_state.get("fail_people"):
            raise api.ApiError(502, "Webex said: boom")
        return {"participants": [{"name": "Dana", "email": "dana@x.com", "role": "host", "joined": "x"}, {"name": "Alex", "email": "alex@x.com", "role": "attendee", "joined": "y"}], "total": 2}
    if path.endswith("/summary"):
        return SUMMARIES[path.split("/")[3]]
    raise AssertionError(path)


api.get = fake_get
from core import tz as _tz  # noqa: E402
_tz._real_browser = getattr(_tz, "_real_browser", _tz.browser)  # kept for the test of the real detection
_tz.browser = lambda: st.session_state.get("browser_tz")  # pretend the browser is in this zone (None: not known, so UTC)
pages._now = lambda: datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)
pages.meetings()
