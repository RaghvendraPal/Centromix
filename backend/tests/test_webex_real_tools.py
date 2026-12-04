"""The adapter against the tool list the official Webex Messaging MCP server publishes
(developer.webex.com/mcp/docs/messaging-mcp-server). Names and scopes come from that page; parameter schemas are NOT
documented there, so the argument handling is tested generically."""
import pytest

from app.core.config import settings
from app.integrations.webex.adapter import WebexAdapter

REAL_TOOLS = [
    "webex-create-message", "webex-edit-message", "webex-delete-message", "webex-get-message", "webex-search-messages",
    "webex-create-space", "webex-get-space", "webex-update-space", "webex-delete-space", "webex-search-spaces",
    "webex-add-membership", "webex-get-membership", "webex-update-membership", "webex-remove-membership",
    "webex-create-webhook", "webex-get-webhook", "webex-update-webhook", "webex-delete-webhook",
    "webex-share-file", "webex-upload-file", "webex-get-file-details", "webex-download-file",
    "webex-create-thread-reply", "webex-get-thread",
]


class StubManager:
    def __init__(self, schemas=None):
        self.schemas, self.calls = schemas or {}, []

    def tools(self, pid):
        return [{"name": n, "description": "", "input_schema": self.schemas.get(n, {}), "read_only": False, "destructive": False}
                for n in REAL_TOOLS]

    async def call_tool(self, pid, tool, args):
        self.calls.append((tool, args))
        return {"is_error": False, "text": "[]", "json": {"items": []}}


def adapter(schemas=None, config=None):
    return WebexAdapter("webex", StubManager(schemas), config or {})


def test_real_tool_names_are_recognized():
    a = adapter()
    assert a.resolve_tool("list_spaces") == "webex-search-spaces"
    assert a.resolve_tool("get_messages") == "webex-search-messages"
    assert a.resolve_tool("send_message") == "webex-create-message"


def test_there_is_no_current_user_tool_and_the_error_says_how_to_proceed():
    with pytest.raises(LookupError) as e:
        adapter().resolve_tool("me")
    assert "tool_map" in str(e.value) and "webex-search-spaces" in str(e.value)


def test_tool_map_can_pin_any_tool():
    assert adapter(config={"tool_map": {"me": "webex-get-membership"}}).resolve_tool("me") == "webex-get-membership"


@pytest.mark.asyncio
async def test_only_declared_arguments_are_sent():
    # a tool that declares roomId only: no size argument may be sent (the server could reject unknown parameters)
    a = adapter({"webex-search-messages": {"properties": {"roomId": {"type": "string"}}}})
    await a._load_messages("R1", 50)
    assert a.m.calls[-1] == ("webex-search-messages", {"roomId": "R1"})
    # a tool that declares a size argument: it is used under its own name
    b = adapter({"webex-search-messages": {"properties": {"roomId": {}, "maxResults": {}}}})
    await b._load_messages("R1", 50)
    assert b.m.calls[-1][1] == {"roomId": "R1", "maxResults": 50}


def test_new_installs_default_to_the_official_server_and_required_scope():
    from app.core.registry import load_catalog
    assert settings.webex_mcp_url == "https://mcp.webexapis.com/mcp/webex-messaging"
    webex = next(c for c in load_catalog() if c["id"] == "webex")
    assert webex["config"]["url"] == settings.webex_mcp_url
    assert "spark:mcp" in webex["config"]["auth"]["scopes"]  # required to connect to the Webex MCP server


@pytest.mark.parametrize("tool, key, matches", [
    ("webex-get-message", "me", False),        # "me" is a substring of "message", not a word of it
    ("webex_get_me", "me", True),
    ("webexGetMe", "me", True),
    ("webex-list-rooms", "list_spaces", True),  # plural/singular
    ("webex-list-room", "list_spaces", True),   # Webex calls spaces "rooms"; singular matches the plural pattern
    ("webex-get-membership", "list_spaces", False),
    ("webex-delete-message", "get_messages", False),
    ("webex-search-messages", "get_messages", True),
    ("webex-get-membership", "me", False),
])
def test_tool_names_match_whole_words_only(tool, key, matches):
    from app.integrations.webex import adapter as mod
    a = WebexAdapter("webex", StubManager(), {})
    a.m.tools = lambda pid: [{"name": tool, "description": "", "input_schema": {}, "read_only": True, "destructive": False}]
    try:
        got = a.resolve_tool(key) == tool
    except LookupError:
        got = False
    assert got is matches, (tool, key)
