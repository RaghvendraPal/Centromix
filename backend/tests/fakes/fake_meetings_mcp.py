"""A fake Webex Meetings MCP server (stdio), built on the low-level API because the real tool has a parameter called `from`."""
import asyncio
import json

import mcp.types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

server = Server("fake-meetings")
RO = types.ToolAnnotations(readOnlyHint=True)
UPCOMING = [
    {"id": "U2", "meetingSeriesId": "S2", "meetingNumber": "222", "title": "1:1 sync", "start": "2026-10-10T15:00:00Z", "end": "2026-10-10T15:30:00Z", "state": "scheduled",
     "meetingType": "scheduledMeeting", "timezone": "UTC", "hostDisplayName": "Dana", "hostEmail": "dana@x.com", "webLink": "https://webex.example/j/222", "sipAddress": "s",
     "invitees": [{"id": "i1", "displayName": "Alex", "email": "alex@x.com", "coHost": False, "panelist": False}]},
    {"id": "U1", "meetingSeriesId": "S1", "meetingNumber": "111", "title": "Sprint planning", "start": "2026-10-11T09:00:00Z", "end": "2026-10-11T10:30:00Z", "state": "scheduled",
     "meetingType": "scheduledMeeting", "timezone": "UTC", "hostDisplayName": "Dana", "hostEmail": "dana@x.com", "webLink": "https://webex.example/j/111", "sipAddress": "s",
     "invitees": [{"id": "i1", "displayName": "Alex", "email": "alex@x.com", "coHost": True, "panelist": False},
                  {"id": "i2", "displayName": "Bo", "email": "bo@x.com", "coHost": False, "panelist": True},
                  {"id": "i3", "displayName": "", "email": "cy@x.com", "coHost": False, "panelist": False}]},
    {"id": "U9", "title": "Too far ahead", "start": "2026-11-30T09:00:00Z", "end": "2026-11-30T10:00:00Z", "state": "scheduled", "meetingType": "scheduledMeeting"},
]
PAST = [  # not in date order on purpose
    {"id": "P2", "scheduledMeetingId": "S", "meetingSeriesId": "S", "title": "Retro", "start": "2026-10-08T14:00:00Z", "end": "2026-10-08T14:45:00Z", "state": "ended",
     "meetingType": "meeting", "timezone": "UTC", "hostDisplayName": "Bo", "hostEmail": "bo@x.com", "webLink": "https://webex.example/p/2", "invitees": []},
    {"id": "P3", "title": "Long ago", "start": "2026-08-01T14:00:00Z", "end": "2026-08-01T15:00:00Z", "state": "ended", "meetingType": "meeting", "hostEmail": "bo@x.com"},
    {"id": "P1", "scheduledMeetingId": "S", "meetingSeriesId": "S", "title": "Design review", "start": "2026-10-09T10:00:00Z", "end": "2026-10-09T11:00:00Z", "state": "ended",
     "meetingType": "meeting", "timezone": "UTC", "hostDisplayName": "Dana", "hostEmail": "dana@x.com", "webLink": "https://webex.example/p/1", "invitees": []},
]


TYPES = {"max": "integer", "maxPerPage": "integer", "includeParticipants": "boolean", "current": "boolean"}


def tool(name, props, desc="x"):
    return types.Tool(name=name, description=desc, inputSchema={"type": "object", "properties": {p: {"type": TYPES.get(p, "string")} for p in props}}, annotations=RO)


@server.list_tools()
async def tools():
    return [tool("webex-list-meetings", ["meetingNumber", "from", "to", "topic", "max", "meetingType", "state", "includeParticipants"]),
            tool("webex-get-meeting-status", ["meetingId", "current", "includeParticipants", "maxPerPage"]),
            tool("webex-get-meeting-summary", ["meetingId"]), tool("webex-create-meeting", ["title", "start"])]


def ok(obj):
    return [types.TextContent(type="text", text=json.dumps(obj))]


def fail(text):
    raise ValueError(text)


@server.call_tool()
async def call(name, a):
    if name == "webex-list-meetings":
        pool = PAST if a.get("meetingType") == "meeting" else UPCOMING
        lo, hi = a.get("from", ""), a.get("to", "9999")
        items = [m for m in pool if lo <= m["start"] < hi and (not a.get("state") or m["state"] == a["state"])]
        if a.get("includeParticipants") is False:
            items = [{k: v for k, v in m.items() if k != "invitees"} for m in items]
        return ok({"data": {"meetings": items[: int(a.get("max") or 10)], "count": len(items), "totalMeetings": len(items), "partialResults": False,
                            "warnings": ["Results were limited to max=1; narrow the date range."] if a.get("max") == 1 else []}, "success": True})
    if name == "webex-get-meeting-status":
        if a["meetingId"] != "P1":
            fail("[NOT_FOUND] no such meeting")
        return ok({"data": {"meeting": {"id": "P1", "title": "Design review"}, "participants": [
            {"displayName": "Dana", "email": "dana@x.com", "role": "Host", "joinTime": "2026-10-09T10:01:00Z"},
            {"displayName": "Alex", "email": "alex@x.com", "role": "Attendee", "joinTime": "2026-10-09T10:05:00Z"}], "totalParticipants": 2}, "success": True})
    if name == "webex-get-meeting-summary":
        if a["meetingId"] == "P1":
            return ok({"data": {"summaryId": "s1", "meetingId": "P1", "status": "ready", "notes": "We agreed on the new layout.", "actionItems": ["Alex: update the mockups", "Dana: share the notes"]}, "success": True})
        fail("[NO_SUMMARY_AVAILABLE][trackingId=x] No AI summary available for this meeting. Ensure Webex AI Assistant was enabled during the meeting."
             if a["meetingId"] == "P2" else "[INVALID_INPUT] Only ended meeting instance IDs are supported.")
    fail("unknown tool")


async def main():
    async with stdio_server() as (r, w):
        await server.run(r, w, server.create_initialization_options())


asyncio.run(main())
