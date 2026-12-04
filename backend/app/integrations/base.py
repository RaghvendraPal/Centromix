"""Contract every integration package implements.

An integration lives in app/integrations/<id>/ and exposes `integration` in its
__init__.py. The platform core discovers it automatically: it gets its API router
mounted and its menu pages shown when a plugin with a matching `adapter` exists.
Plugins without an integration package still work through generic MCP tools + chat.
"""
from dataclasses import dataclass, field
from typing import Protocol

from fastapi import APIRouter


@dataclass(frozen=True)
class MenuItem:
    label: str
    page: str  # page key resolved by the frontend integration of the same id
    icon: str = ""


@dataclass(frozen=True)
class Integration:
    id: str  # matches Plugin.adapter
    menu: list[MenuItem] = field(default_factory=list)
    router: APIRouter | None = None  # mounted under /api


class MessagingAdapter(Protocol):
    """Normalized messaging surface. Webex implements it; Circuit/Email can reuse it."""

    plugin_id: str

    async def me(self) -> dict: ...
    async def list_spaces(self) -> list[dict]: ...
    async def get_messages(self, space_id: str, limit: int = 100) -> list[dict]: ...
