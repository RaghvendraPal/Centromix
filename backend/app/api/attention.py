from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..core import attention
from ..core.auth import require_admin
from .schemas import ADMIN_ONLY, OkOut, Out, errors

router = APIRouter(prefix="/attention", tags=["attention"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)


class AttentionItemOut(Out):
    id: str
    source: str = Field(description="The integration that found it, for example `webex` or `jira-bridge`.")
    kind: str = Field(description="`mention`, `direct`, `thread`, `assigned`, `due`, `blocked` or `watching`.")
    title: str
    detail: str = Field(description="The plain reason the scan found.")
    why: str = Field(description="A one-line reason and next step written by the model; empty when that is switched off.")
    priority: int = Field(description="0-100, rule based. Higher is more urgent.")
    activity_at: str = Field(description="When the latest activity on the item happened (ISO 8601). The list is sorted by it, newest first.")
    status: str = Field(description="`new`, `seen` or `snoozed`.")
    snoozed_until: str | None = None
    meta: dict = Field(description="References for actions: space or issue ids and links.")
    first_seen: str
    last_seen: str


class AttentionStatusOut(Out):
    enabled: bool
    interval_minutes: int
    last_started: str | None = None
    last_finished: str | None = None
    ok: bool | None = Field(None, description="False when a source failed in the last scan (its items are kept).")
    summary: dict = Field(description="Per integration: counts found, or the error.")
    open: int = Field(description="Items shown on the list.")
    new: int = Field(description="Items not yet seen.")


class IdsIn(BaseModel):
    ids: list[str] = Field(min_length=1)
    hours: float = Field(4, gt=0, le=24 * 14, description="For snooze: how long to hide the items.")


@router.get("/status", response_model=AttentionStatusOut, summary="Attention scan status",
            description="**Admin.** Whether the background scan is on, when it last ran and what it found.")
def status():
    return attention.status()


@router.get("", response_model=list[AttentionItemOut], summary="Things that need my attention",
            description="**Admin.** The saved list, newest activity first. Done and snoozed items are left out.")
def items(source: str | None = None, limit: int = 100):
    return attention.list_items(source, limit=min(limit, 200))


@router.post("/scan", response_model=AttentionStatusOut, responses=errors(409), summary="Scan now",
             description="**Admin.** Runs the scan immediately (can take a minute or two) and returns the new status.")
async def scan_now(request: Request):
    result = await attention.scan(request.app.state)
    if result.get("skipped"):
        raise HTTPException(409, result["skipped"])
    return attention.status()


@router.post("/done", response_model=OkOut, summary="Mark items done",
             description="**Admin.** Hides the items until there is new activity on them.")
def done(body: IdsIn):
    attention.set_status(body.ids, "done")
    return {"ok": True}


@router.post("/snooze", response_model=OkOut, summary="Snooze items",
             description="**Admin.** Hides the items for `hours` (default 4); they return afterwards or on new activity.")
def snooze(body: IdsIn):
    attention.set_status(body.ids, "snoozed", body.hours)
    return {"ok": True}


@router.post("/seen", response_model=OkOut, summary="Mark everything seen",
             description="**Admin.** Marks all new items as seen. They stay on the list.")
def seen():
    attention.mark_all_seen()
    return {"ok": True}
