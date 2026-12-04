"""A tiny fake Webex MCP server (stdio) used by the API contract tests."""
import json
import sys

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("fake-webex")
MSGS = {
    "R1": [{"id": "M1", "roomId": "R1", "personEmail": "b@x.com", "text": "hi Alex Doe please review",
            "created": "2026-10-10T09:00:00Z", "mentionedPeople": ["ME1"]},
           {"id": "M2", "roomId": "R1", "personEmail": "c@x.com", "text": "lunch?", "created": "2026-10-10T09:30:00Z"}],
    "R2": [{"id": "M3", "roomId": "R2", "personEmail": "c@x.com", "text": "noise", "created": "2026-10-09T09:00:00Z"}],
}


if "--no-me" not in sys.argv:  # the real Webex MCP server has no "current user" tool

    @mcp.tool()
    def webex_get_me() -> str:
        return json.dumps({"id": "ME1", "displayName": "Alex Doe", "emails": ["a@x.com"]})


@mcp.tool()
def webex_list_rooms() -> str:
    return json.dumps({"items": [
        {"id": "R1", "title": "Team Alpha", "type": "group", "lastActivity": "2026-10-10T10:00:00Z"},
        {"id": "R2", "title": "Random", "type": "group", "lastActivity": "2026-10-09T10:00:00Z"},
        {"id": "R3", "title": "Busy room", "type": "group", "lastActivity": "2026-10-08T07:00:00Z"},
        {"id": "R4", "title": "Release threads", "type": "group", "lastActivity": "2026-10-10T08:15:00Z"},
        {"id": "R5", "title": "Anna Smith", "type": "direct", "lastActivity": "2026-10-10T10:30:00Z"},
        {"id": "R6", "title": "Ben Ortiz", "type": "direct", "lastActivity": "2026-10-10T09:05:00Z"}]})


# a busy room for paging tests: 7 messages, one per hour
MSGS["R3"] = [{"id": f"P{i}", "roomId": "R3", "personEmail": "p@x.com", "text": f"msg {i}", "created": f"2026-10-10T{i:02d}:00:00.000Z"}
              for i in range(1, 8)]


# a room with threads: T1 has two replies, T4 is a plain message
MSGS["R4"] = [
    {"id": "T1", "roomId": "R4", "personEmail": "a@x.com", "text": "release plan?", "created": "2026-10-10T08:00:00.000Z"},
    {"id": "T2", "roomId": "R4", "personEmail": "b@x.com", "text": "draft is ready", "created": "2026-10-10T08:05:00.000Z", "parentId": "T1"},
    {"id": "T4", "roomId": "R4", "personEmail": "c@x.com", "text": "unrelated", "created": "2026-10-10T08:10:00.000Z"},
    {"id": "T3", "roomId": "R4", "personEmail": "b@x.com", "text": "thanks", "created": "2026-10-10T08:15:00.000Z", "parentId": "T1"},
]


# direct spaces: Anna wrote last (waiting for a reply), the user (a@x.com) answered Ben last
MSGS["R5"] = [{"id": "D4", "roomId": "R5", "personEmail": "a@x.com", "text": "sure, send it over", "created": "2026-10-10T10:00:00.000Z"},
              {"id": "D1", "roomId": "R5", "personEmail": "anna@x.com", "text": "can you review the plan?", "created": "2026-10-10T10:30:00.000Z"}]
MSGS["R6"] = [{"id": "D2", "roomId": "R6", "personEmail": "ben@x.com", "text": "ping", "created": "2026-10-10T09:00:00.000Z"},
              {"id": "D3", "roomId": "R6", "personEmail": "a@x.com", "text": "on it", "created": "2026-10-10T09:05:00.000Z"}]
MEMBERS = {"R5": ["a@x.com", "anna@x.com"], "R6": ["a@x.com", "ben@x.com"], "R1": ["a@x.com", "b@x.com", "c@x.com"]}


def _page(room_id, max=50, before="", parent_id="", message_id="", mentioned=""):
    """What the real server does: newest first, max=N gives the newest N, `before` gives the ones older than it."""
    if message_id:  # like the real server: a single message comes wrapped in an envelope
        one = next(m for ms in MSGS.values() for m in ms if m["id"] == message_id)
        return json.dumps({"mode": "single", "success": True, "messageId": message_id, "message": one, "roomId": one["roomId"]})
    msgs = sorted(MSGS.get(room_id, []), key=lambda m: m["created"], reverse=True)
    if parent_id:
        msgs = [m for m in msgs if m.get("parentId") == parent_id]
    if mentioned == "me":  # the real server resolves "me" to the signed-in user (ME1 here)
        msgs = [m for m in msgs if "ME1" in m.get("mentionedPeople", [])]
    if before:
        msgs = [m for m in msgs if m["created"] < before]
    msgs = msgs[:max]
    return json.dumps({"success": True, "count": len(msgs), "totalMessages": len(msgs), "messages": msgs, "roomId": room_id})


if "--no-before" in sys.argv:  # a server whose message search cannot page

    @mcp.tool()
    def webex_list_messages(roomId: str, max: int = 50) -> str:
        return _page(roomId, max)
else:

    @mcp.tool()
    def webex_list_messages(roomId: str = "", max: int = 50, before: str = "", parentId: str = "", messageId: str = "",
                            mentionedPeople: str = "") -> str:
        return _page(roomId, max, before, parentId, messageId, mentionedPeople)


@mcp.tool()
def webex_get_membership(roomId: str) -> str:
    return json.dumps({"memberships": [{"personEmail": e, "roomId": roomId} for e in MEMBERS.get(roomId, [])]})


@mcp.tool()
def webex_create_message(roomId: str, markdown: str, parentId: str = "") -> str:
    return json.dumps({"id": "NEW", "roomId": roomId, "parentId": parentId})


if __name__ == "__main__":
    mcp.run()
