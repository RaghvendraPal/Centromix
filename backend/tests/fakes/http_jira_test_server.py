"""Loopback-only MCP fixture used to verify the live HTTP transport."""
from fake_jira_mcp import mcp

mcp.settings.host = "127.0.0.1"
mcp.settings.port = 18375
mcp.run(transport="streamable-http")
