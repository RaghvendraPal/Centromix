"""Webex adapter: normalizes whatever the connected Webex MCP returns.

MCP servers name their tools differently, so tool names are resolved by
(1) an explicit override in plugin config `tool_map`, else (2) keyword matching
against the tools discovered via list_tools. Verify against your server and pin
names in `config.tool_map` if matching picks the wrong tool, e.g.
    {"list_spaces": "webex-search-spaces", "get_messages": "webex-search-messages", "me": "<a tool that returns the current user>"}
The official Webex Messaging MCP server (mcp.webexapis.com/mcp/webex-messaging) exposes webex-search-spaces,
webex-get-space, webex-search-messages, webex-get-message, webex-get-thread, webex-create-message, ... and NO tool that
returns the current user, so `me` cannot be resolved there (see docs/DESIGN.md 9.1)
"""
import re
from typing import Any

from app.core import cache
from app.core.runtime_settings import rt
from app.core.mcp_manager import MCPClientManager

def _tokens(name: str) -> set[str]:
    """Whole words of a tool name (webex-get-message, webexGetMessage, webex_get_message -> webex, get, message),
    with a trailing plural 's' dropped so "rooms" matches "room"."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words}


# each alternative: ALL fragments must be whole words of the tool name (never substrings: "me" is inside "message")
KEYWORDS: dict[str, list[list[str]]] = {
    "me": [["get", "me"], ["whoami"], ["current", "user"], ["my", "details"], ["people", "me"]],
    # order matters: the first alternative that matches any tool wins. Listing/search tools come before "get" tools
    # because a "get" tool usually fetches ONE object by id.
    "list_spaces": [["list", "rooms"], ["list", "spaces"], ["search", "spaces"], ["get", "rooms"], ["get", "spaces"]],
    "get_messages": [["list", "messages"], ["search", "messages"], ["get", "messages"], ["room", "messages"]],
    "send_message": [["create", "message"], ["send", "message"], ["post", "message"]],
    # the tool that fetches ONE message by id, and lists a thread's replies (webex-get-message on the official server)
    "get_message": [["get", "message"]],
    "get_members": [["get", "membership"], ["list", "memberships"], ["search", "memberships"]],
}
ARG_NAMES = {
    "get_messages": ("roomId", "room_id", "spaceId", "space_id"),
    "send_message": ("roomId", "room_id", "spaceId", "space_id"),
}


_known_tools: dict[str, list[dict]] = {}


class WebexAdapter:
    def __init__(self, plugin_id: str, manager: MCPClientManager, config: dict) -> None:
        self.plugin_id = plugin_id
        self.m = manager
        self.tool_map: dict[str, str] = config.get("tool_map", {})

    def _tools(self) -> list[dict]:
        """The server's tools. While the connection is down the live list is empty; the last known one keeps lookups and
        parameter checks working, and the call itself reconnects (see MCPClientManager.call_tool)."""
        live = self.m.tools(self.plugin_id)
        if live:
            _known_tools[self.plugin_id] = live
        return live or _known_tools.get(self.plugin_id, [])

    # ---- tool resolution -------------------------------------------------
    def resolve_tool(self, key: str) -> str:
        if key in self.tool_map:
            return self.tool_map[key]
        tools = self._tools()
        for alt in KEYWORDS[key]:
            want = {f[:-1] if len(f) > 3 and f.endswith("s") else f for f in alt}
            for t in tools:
                if want <= _tokens(t["name"]):
                    return t["name"]
        raise LookupError(
            f"no Webex MCP tool found for '{key}'. Set config.tool_map. "
            f"Available: {[t['name'] for t in tools]}"
        )

    def tool_for(self, *keys: str) -> str:
        """The first of these tool roles that this server has."""
        for k in keys:
            try:
                return self.resolve_tool(k)
            except LookupError:
                continue
        raise LookupError(f"no Webex MCP tool found for any of {', '.join(keys)}")

    def _arg_name(self, key: str, tool: str) -> str:
        schema = next((t["input_schema"] for t in self._tools() if t["name"] == tool), {}) or {}
        props = schema.get("properties", {})
        for cand in ARG_NAMES.get(key, ()):
            if cand in props:
                return cand
        return ARG_NAMES[key][0]

    async def _call(self, key: str, args: dict | None = None) -> Any:
        tool = self.resolve_tool(key)
        res = await self.m.call_tool(self.plugin_id, tool, args or {})
        if res["is_error"]:
            raise RuntimeError(res["text"][:500])
        return res["json"] if res["json"] is not None else res["text"]

    # ---- normalized API --------------------------------------------------
    async def me(self) -> dict:
        async def load():
            p = await self._call("me")
            p = p if isinstance(p, dict) else {}
            emails = p.get("emails") or ([p["email"]] if p.get("email") else [])
            return {"id": p.get("id", ""), "emails": emails, "displayName": p.get("displayName", "")}

        return await cache.cached(f"p:{self.plugin_id}:me", load, ttl=3600)

    async def list_spaces(self) -> list[dict]:
        # The Webex server needs ~25 s to return every space, so serve the last list immediately and refresh it behind
        # the scenes (fresh for 5 minutes, usable for an hour).
        return await cache.cached_swr(f"p:{self.plugin_id}:spaces2", self._load_spaces, max(rt.cache_ttl, 300))

    async def _load_spaces(self) -> list[dict]:
        raw = _items(await self._call("list_spaces"), ("items", "rooms", "spaces"))
        return [
            {
                "id": s.get("id", ""),
                "title": s.get("title") or s.get("name") or "(untitled)",
                "type": s.get("type", ""),
                "lastActivity": s.get("lastActivity") or s.get("last_activity") or "",
            }
            for s in raw
        ]

    async def get_messages(self, space_id: str, limit: int = 100, before: str | None = None, fresh: bool = False) -> list[dict]:
        """The newest `limit` messages (optionally only those older than `before`, an ISO timestamp), oldest first.
        The server returns newest first and `before` continues exactly where the previous page stopped."""
        async def load():
            return await self._load_messages(space_id, limit, before)

        key = f"p:{self.plugin_id}:msgs:{space_id}:{limit}:{before or ''}"
        if fresh:
            await cache.delete(key)
        return await cache.cached(key, load, rt.cache_ttl // 2 or 1)

    async def _load_messages(self, space_id: str, limit: int, before: str | None = None, parent_id: str | None = None) -> list[dict]:
        tool = self.tool_for("get_message", "get_messages") if parent_id else self.resolve_tool("get_messages")
        schema = next((t["input_schema"] for t in self._tools() if t["name"] == tool), {}) or {}
        props = schema.get("properties", {})
        args = {self._arg_name("get_messages", tool): space_id}
        for name in ("max", "limit", "maxResults"):  # only send a size argument the tool actually declares
            if name in props:
                args[name] = limit
                break
        if before:
            if "before" not in props:  # without a cursor the next page would just repeat the first one
                raise NotImplementedError("this server's message search cannot return older messages (no `before` parameter)")
            args["before"] = before
        if parent_id:
            if "parentId" not in props:
                raise NotImplementedError("this server cannot list thread replies (no `parentId` parameter)")
            args["parentId"] = parent_id
        res = await self.m.call_tool(self.plugin_id, tool, args)
        if res["is_error"]:
            raise RuntimeError(res["text"][:500])
        raw = _items(res["json"] if res["json"] is not None else [], ("items", "messages"))
        msgs = [
            {
                "id": m.get("id", ""),
                "spaceId": m.get("roomId") or space_id,
                "personId": m.get("personId", ""),
                "personEmail": m.get("personEmail", ""),
                "text": m.get("text") or m.get("markdown") or "",
                "html": m.get("html", ""),
                "created": m.get("created", ""),
                "parentId": m.get("parentId", ""),
                "mentionedPeople": m.get("mentionedPeople") or [],
                "mentionedGroups": m.get("mentionedGroups") or [],
            }
            for m in raw
        ]
        return sorted(msgs, key=lambda x: x["created"])  # oldest -> newest

    async def raw_messages(self, args: dict) -> list[dict]:
        """Messages from the single-message/list tool with any arguments the caller knows it declares (for example
        `mentionedPeople`), normalised like get_messages and returned oldest first."""
        tool = self.tool_for("get_message", "get_messages")
        props = next((t["input_schema"] for t in self._tools() if t["name"] == tool), {}).get("properties", {})
        res = await self.m.call_tool(self.plugin_id, tool, {k: v for k, v in args.items() if k in props})
        if res["is_error"]:
            raise RuntimeError(res["text"][:500])
        raw = _items(res["json"] if res["json"] is not None else [], ("items", "messages"))
        return sorted(({"id": m.get("id", ""), "spaceId": m.get("roomId", ""), "personId": m.get("personId", ""),
                        "personEmail": m.get("personEmail", ""), "text": m.get("text") or m.get("markdown") or "",
                        "created": m.get("created", ""), "parentId": m.get("parentId", ""),
                        "mentionedPeople": m.get("mentionedPeople") or []} for m in raw), key=lambda x: x["created"])

    async def members(self, space_id: str) -> list[dict]:
        tool = self.resolve_tool("get_members")
        res = await self.m.call_tool(self.plugin_id, tool, {"roomId": space_id})
        if res["is_error"]:
            raise RuntimeError(res["text"][:500])
        return _items(res["json"] if res["json"] is not None else [], ("items", "memberships", "members"))

    async def get_thread(self, space_id: str, parent_id: str, fresh: bool = False) -> dict:
        """One thread: the parent message and its replies (oldest first, at most 100)."""
        async def load():
            tool = self.tool_for("get_message", "get_messages")
            res = await self.m.call_tool(self.plugin_id, tool, {"messageId": parent_id})
            if res["is_error"]:
                raise RuntimeError(res["text"][:500])
            j = res["json"] if isinstance(res["json"], dict) else {}
            p = j.get("message") or {}
            parent = {"id": p.get("id", parent_id), "spaceId": p.get("roomId") or space_id, "personId": p.get("personId", ""),
                      "personEmail": p.get("personEmail", ""), "text": p.get("text") or p.get("markdown") or "",
                      "html": p.get("html", ""), "created": p.get("created", ""), "parentId": p.get("parentId", ""),
                      "mentionedPeople": p.get("mentionedPeople") or [], "mentionedGroups": p.get("mentionedGroups") or []}
            replies = await self._load_messages(space_id, 100, None, parent_id)
            return {"parent": parent, "replies": replies, "truncated": len(replies) >= 100}

        key = f"p:{self.plugin_id}:thread:{space_id}:{parent_id}"
        if fresh:
            await cache.delete(key)
        return await cache.cached(key, load, rt.cache_ttl // 2 or 1)

    async def send_message(self, space_id: str, text: str, parent_id: str | None = None) -> dict:
        """WRITE action. Callers must have explicit user confirmation."""
        tool = self.resolve_tool("send_message")
        schema = next((t["input_schema"] for t in self._tools() if t["name"] == tool), {}) or {}
        props = schema.get("properties", {})
        body_key = next((k for k in ("markdown", "text", "message") if k in props), "text")
        args = {self._arg_name("send_message", tool): space_id, body_key: text}
        if parent_id:
            if "parentId" not in props:
                raise RuntimeError("this server cannot post thread replies (no `parentId` parameter)")
            args["parentId"] = parent_id
        res = await self.m.call_tool(self.plugin_id, tool, args)
        if res["is_error"]:
            raise RuntimeError(res["text"][:500])
        await cache.invalidate_prefix(f"p:{self.plugin_id}:msgs:{space_id}:")
        await cache.invalidate_prefix(f"p:{self.plugin_id}:thread:{space_id}:")
        await cache.delete(f"p:{self.plugin_id}:spaces2")
        return {"ok": True, "result": res["json"] if res["json"] is not None else res["text"]}


def _items(payload: Any, keys: tuple[str, ...]) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if isinstance(payload, dict):
        for k in keys:
            if isinstance(payload.get(k), list):
                return payload[k]
    return []


def strip_html(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s)
