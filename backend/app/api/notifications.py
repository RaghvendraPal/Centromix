from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from ..core import notifications
from ..core.auth import require_admin
from .schemas import ADMIN_ONLY, Out

router = APIRouter(prefix="/notifications", tags=["notifications"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)


class NotificationOut(Out):
    id: int
    created_at: str
    source: str = Field(description="The integration id.")
    source_name: str = Field(description="The integration's name, for showing.")
    kind: str = Field(description="`mention`, `direct`, `review`, `feedback`, `reply`, `meeting`, `assigned`, `due`, `blocked`, ... or `more`.")
    title: str
    detail: str
    priority: int
    url: str = Field(description="A link to the thing in its own system, or empty.")
    reason: str = Field(description="`new` (a new item), `activity` (new activity on an item that was done or seen) or `more` (the rest, summarised).")
    seen: bool


class FeedOut(Out):
    latest: int = Field(description="The highest notification id so far (0 when there is none).")
    last_seen: int = Field(description="The highest id the user has seen.")
    unseen: int = Field(description="How many notifications are newer than `last_seen`.")
    items: list[NotificationOut] = []


class SeenIn(BaseModel):
    up_to: int | None = Field(None, ge=0, description="Mark everything up to this id as seen; empty means everything so far.")


@router.get("", response_model=FeedOut, summary="Notifications",
            description="**Admin.** `after=<id>`: the notifications newer than that id, oldest first (what a client has not shown yet; pass the `latest` of "
                        "the previous answer). `recent=<n>`: the newest n, newest first. Without either, only `latest`, `last_seen` and `unseen` "
                        "come back, so a client that just started can begin without replaying old ones.")
def feed(after: int | None = Query(None, ge=0), recent: int = Query(0, ge=0, le=30), limit: int = Query(50, ge=1, le=100)):
    return notifications.feed(after, recent, limit)


@router.post("/seen", response_model=FeedOut, summary="Mark notifications as seen",
             description="**Admin.** Everything up to `up_to` (default: everything so far) counts as seen; the badge count drops accordingly.")
def seen(body: SeenIn):
    return notifications.mark_seen(body.up_to)
