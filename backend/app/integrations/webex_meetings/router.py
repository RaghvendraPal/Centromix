"""Webex Meetings page: the meetings the connected Webex user is part of, upcoming (cards) and past (a list, with participants and
the AI summary on demand). Uses the Webex Meetings MCP tools (webex-list-meetings, webex-get-meeting-status,
webex-get-meeting-summary). Admin only: the Webex sign-in belongs to the administrator who connected it.

The Webex Meetings server has no tool to accept, decline or tentatively accept an invitation, so this page cannot do that."""
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field

from app.api.schemas import ADMIN_ONLY, Out, errors
from app.core import cache
from app.core.auth import require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/meetings", tags=["meetings"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)
LIST_TOOL = "webex-list-meetings"
CACHE_SECONDS = 300  # a meetings list is slow (several Webex calls) and changes slowly


class PersonOut(Out):
    name: str = ""
    email: str = ""
    role: str = Field("", description="`host`, `co-host`, `panelist`, or empty for an ordinary invitee.")
    joined: str = Field("", description="When the person joined (past meetings only).")


class MeetingOut(Out):
    id: str
    title: str = ""
    start: str = Field("", description="ISO 8601, UTC.")
    end: str = ""
    duration_minutes: int = 0
    state: str = Field("", description="`scheduled`, `inProgress`, `ended`, ...")
    timezone: str = ""
    host: PersonOut | None = None
    link: str = Field("", description="The link that joins the meeting.")
    number: str = ""
    series_id: str = ""
    agenda: str = Field("", description="Empty: the Webex Meetings server does not return an agenda.")
    participants: list[PersonOut] = []
    participant_count: int = 0


class MeetingsOut(Out):
    meetings: list[MeetingOut]
    partial: bool = Field(False, description="True when Webex could not return everything (see `warnings`).")
    warnings: list[str] = []


class ParticipantsOut(Out):
    participants: list[PersonOut]
    total: int = 0


class SummaryOut(Out):
    available: bool
    notes: str = ""
    action_items: list[str] = []
    message: str = Field("", description="Why there is no summary, when `available` is false.")


def _plugin(request: Request):
    reg, mgr = request.app.state.registry, request.app.state.manager
    for row in reg.list_all():
        if row.enabled and mgr.is_ready(row.id) and LIST_TOOL in {t["name"] for t in mgr.tools(row.id)}:
            return row, mgr
    raise HTTPException(409, "No connected Webex Meetings integration was found. Add 'Webex Meetings' under Admin → Integrations, "
                             "sign in with OAuth and make sure it shows as connected.")


async def _call(mgr, row, tool: str, args: dict) -> dict:
    try:
        res = await mgr.call_tool(row.id, tool, args)
    except TimeoutError as e:
        raise HTTPException(502, "Webex did not answer in time. Try again in a moment.") from e
    if res["is_error"]:
        text = res["text"]
        if "NO_SUMMARY_AVAILABLE" in text:
            raise LookupError(text)
        raise HTTPException(502, f"Webex said: {text[:300]}")
    return res["json"] if isinstance(res["json"], dict) else {}


def _t(value: str) -> str:
    return value if value.endswith("Z") or "+" in value[10:] else (value + "Z" if value else "")


def _minutes(start: str, end: str) -> int:
    try:
        a, b = (datetime.fromisoformat(x.replace("Z", "+00:00")) for x in (start, end))
    except ValueError:
        return 0
    return max(int((b - a).total_seconds() // 60), 0)


def _person(name: str, email: str, role: str = "", joined: str = "") -> dict:
    return {"name": name or "", "email": email or "", "role": role, "joined": joined}


def _meeting(m: dict) -> dict:
    inv = []
    for i in m.get("invitees") or []:
        role = "co-host" if i.get("coHost") else "panelist" if i.get("panelist") else ""
        inv.append(_person(i.get("displayName") or i.get("email") or "", i.get("email") or "", role))
    host = _person(m.get("hostDisplayName") or m.get("hostEmail") or "", m.get("hostEmail") or "", "host") if (m.get("hostDisplayName") or m.get("hostEmail")) else None
    return {"id": m.get("id", ""), "title": m.get("title") or "", "start": _t(m.get("start") or ""), "end": _t(m.get("end") or ""),
            "duration_minutes": _minutes(_t(m.get("start") or ""), _t(m.get("end") or "")), "state": m.get("state") or "", "timezone": m.get("timezone") or "",
            "host": host, "link": m.get("webLink") or "", "number": m.get("meetingNumber") or "", "series_id": m.get("meetingSeriesId") or "",
            "agenda": str(m.get("agenda") or m.get("description") or ""), "participants": inv, "participant_count": len(inv)}


def _stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def now() -> datetime:
    return datetime.now(timezone.utc)


async def _listing(mgr, row, key: str, args: dict, fresh: bool) -> dict:
    full = f"p:{row.id}:meetings:{key}"
    if fresh:
        await cache.delete(full)

    async def load():
        data = await _call(mgr, row, LIST_TOOL, args)
        return data.get("data") or {}

    return await cache.cached(full, load, CACHE_SECONDS)


@router.get("/upcoming", response_model=MeetingsOut, responses=errors(409, 502), summary="Upcoming meetings",
            description="**Admin.** Meetings the connected Webex user is part of, from now to `days` ahead, soonest first, with their invitees. "
                        "The answer is kept for five minutes; `fresh=true` asks Webex again.")
async def upcoming(request: Request, days: int = Query(14, ge=1, le=60), limit: int = Query(30, ge=1, le=100), fresh: bool = False):
    row, mgr = _plugin(request)
    start = now()
    data = await _listing(mgr=mgr, row=row, key=f"up:{days}:{limit}", fresh=fresh,
                          args={"from": _stamp(start), "to": _stamp(start + timedelta(days=days)), "max": limit, "includeParticipants": True})
    items = sorted((_meeting(m) for m in data.get("meetings", [])), key=lambda m: m["start"])
    return {"meetings": items, "partial": bool(data.get("partialResults")), "warnings": [w for w in data.get("warnings", []) if "limited to max" not in w]}


@router.get("/past", response_model=MeetingsOut, responses=errors(409, 502), summary="Past meetings",
            description="**Admin.** Meetings that already ended in the last `days` days that the connected Webex user was part of, newest first. "
                        "Each is a real meeting instance: its `id` works for participants and the AI summary.")
async def past(request: Request, days: int = Query(30, ge=1, le=90), limit: int = Query(40, ge=1, le=100), fresh: bool = False):
    row, mgr = _plugin(request)
    end = now()
    data = await _listing(mgr=mgr, row=row, key=f"past:{days}:{limit}", fresh=fresh,
                          args={"from": _stamp(end - timedelta(days=days)), "to": _stamp(end), "max": limit, "state": "ended",
                                "meetingType": "meeting", "includeParticipants": False})
    items = sorted((_meeting(m) for m in data.get("meetings", [])), key=lambda m: m["start"], reverse=True)
    return {"meetings": items, "partial": bool(data.get("partialResults")), "warnings": [w for w in data.get("warnings", []) if "limited to max" not in w]}


@router.get("/{meeting_id}/participants", response_model=ParticipantsOut, responses=errors(409, 502), summary="Who took part in a past meeting",
            description="**Admin.** The people who joined an ended meeting, with their role and when they joined (up to 200).")
async def participants(meeting_id: str, request: Request):
    row, mgr = _plugin(request)
    data = (await _call(mgr, row, "webex-get-meeting-status", {"meetingId": meeting_id, "includeParticipants": True, "maxPerPage": 100})).get("data") or {}
    people = [_person(p.get("displayName") or p.get("email") or "", p.get("email") or "", (p.get("role") or "").lower(), _t(p.get("joinTime") or ""))
              for p in (data.get("participants") or [])[:200]]
    return {"participants": people, "total": int(data.get("totalParticipants") or len(people))}


@router.get("/{meeting_id}/summary", response_model=SummaryOut, responses=errors(409, 502), summary="AI summary of a past meeting",
            description="**Admin.** The Webex AI Assistant's notes and action items for an ended meeting. `available` is false when there is none "
                        "(for example the AI Assistant was not on during the meeting), with the reason in `message`.")
async def summary(meeting_id: str, request: Request):
    row, mgr = _plugin(request)
    try:
        data = (await _call(mgr, row, "webex-get-meeting-summary", {"meetingId": meeting_id})).get("data") or {}
    except LookupError:
        return {"available": False, "notes": "", "action_items": [], "message": "Webex has no AI summary for this meeting. The Webex AI Assistant must have been on during it."}
    return {"available": True, "notes": str(data.get("notes") or ""), "action_items": [str(a) for a in data.get("actionItems") or []], "message": ""}
