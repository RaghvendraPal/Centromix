"""Tools implemented inside the hub (not by an MCP server) that belong to an integration. They are offered to the chat agent
next to the MCP tools of the same integration, so an agent can use them in the same loop.

An integration registers a provider: `register(adapter_id, provider)` where provider(row, mgr) returns a list of
NativeTool. `handler(args)` is awaited when the model calls the tool.
"""
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass(frozen=True)
class NativeTool:
    name: str
    description: str
    input_schema: dict
    handler: Callable[[dict], Awaitable[Any]]
    read_only: bool = True  # read-only tools run without asking; others pause for approval


_providers: dict[str, Callable] = {}


def register(adapter_id: str, provider: Callable) -> None:
    _providers[adapter_id] = provider


def tools_for(row, mgr) -> list[NativeTool]:
    provider = _providers.get(row.adapter or "")
    return list(provider(row, mgr)) if provider else []
