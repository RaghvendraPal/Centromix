import asyncio
import logging
from typing import Any

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.schemas import AUTHED, Out, errors

from .adapter import WebexAdapter
from app.core.db import SessionLocal
from .models import Summary
from . import agent_tools, summarizer

router = APIRouter(prefix="/webex", tags=["webex"], responses={**AUTHED, **errors(409)})


class SpaceOut(Out):
    id: str
    title: str
    type: str = ""
    lastActivity: str = ""
    mention_count: int | None = Field(None, description="Only with `mentions_only=true`.")


class MessageOut(Out):
    id: str
    spaceId: str = ""
    personId: str = ""
    personEmail: str = ""
    text: str = ""
    html: str = ""
    created: str = ""
    parentId: str = Field("", description="Set on a thread reply: the id of the message it replies to.")
    mentionedPeople: list[str] = []
    mentionedGroups: list[str] = []


class ThreadOut(Out):
    parent: MessageOut
    replies: list[MessageOut] = Field(description="Oldest first, at most 100.")
    truncated: bool = Field(False, description="True when the thread has more replies than were returned.")


class MentionGroupOut(Out):
    space: SpaceOut
    messages: list[MessageOut]


class SendOut(Out):
    ok: bool
    result: Any = None


class SummaryOut(Out):
    id: int
    space_id: str
    space_title: str = ""
    msg_count: int
    mentions_me: bool
    summary: str = Field(description="Markdown summary: TL;DR, decisions, action items, questions for me.")
    created_at: str
PLUGIN_ID = "webex"
log = logging.getLogger(__name__)
_sem = asyncio.Semaphore(5)


def adapter(request: Request) -> WebexAdapter:
    reg, mgr = request.app.state.registry, request.app.state.manager
    row = reg.get(PLUGIN_ID)
    if not row.enabled:
        raise HTTPException(409, "Webex plugin is disabled")
    if not mgr.is_ready(PLUGIN_ID):
        raise HTTPException(409, f"Webex plugin is not connected ({reg.info(row)['status']})")
    return WebexAdapter(PLUGIN_ID, mgr, row.config)


async def _me(a: WebexAdapter) -> dict:
    """The signed-in user, when the server can say (only used to flag mentions in summaries). Mentions pages do not need it."""
    try:
        return await a.me()
    except LookupError:
        log.info("no tool to identify the current user: mention flags in summaries are skipped")
        return {"id": "", "emails": [], "displayName": ""}


PAUSED = ("Webex paused our requests for a moment (its gateway protects itself after repeated failures). Wait a minute, then try again.")


async def _spaces(a: WebexAdapter) -> list[dict]:
    """The spaces, or a clear error: Webex being slow or refusing is not a server fault of ours."""
    try:
        return await a.list_spaces()
    except agent_tools.GatewayPaused as e:
        raise HTTPException(503, PAUSED) from e
    except (RuntimeError, TimeoutError, asyncio.TimeoutError, LookupError) as e:
        text = str(e)
        raise HTTPException(503 if "circuit" in text.lower() else 502,
                            PAUSED if "circuit" in text.lower() else f"Webex did not answer ({type(e).__name__}{': ' + text[:120] if text else ''}). Try again in a moment.") from e


async def _recent(a: WebexAdapter, space: dict, limit: int = 50):
    async with _sem:
        try:
            return space, await a.get_messages(space["id"], limit)
        except Exception:  # noqa: BLE001  one bad space must not fail the list
            return space, []


@router.get("/spaces", response_model=list[SpaceOut], response_model_exclude_none=True,
            responses={200: {"description": "Successful Response", "headers": {"X-Total-Count": {
                "description": "How many spaces match the filters in total (before `limit`/`offset`), for building page controls.",
                "schema": {"type": "integer"}}}}},
            summary="List Webex spaces",
            description="Spaces, newest activity first. `q` filters by title, `unread_only` keeps spaces with "
                        "activity after the last summary, `mentions_only` keeps spaces that mention you (slower: it "
                        "reads recent messages). Without `limit` every matching space is returned; with `limit` and "
                        "`offset` you get one page, and the `X-Total-Count` header says how many match in total. "
                        "Returns 409 while the Webex MCP is not connected.")
async def spaces(request: Request, response: Response, q: str = "", mentions_only: bool = False, unread_only: bool = False,
                 limit: int | None = Query(None, ge=1, le=500, description="Page size. Omit for all matching spaces."),
                 offset: int = Query(0, ge=0, description="How many matching spaces to skip (with `limit`).")):
    a = adapter(request)
    items = await _spaces(a)
    if q:
        items = [s for s in items if q.lower() in s["title"].lower()]
    if unread_only:
        items = [s for s in items if summarizer.has_new(PLUGIN_ID, s)]
    if mentions_only:  # Webex finds the mentions itself: the 15 most recently active spaces, mentions of the last day
        groups, _, _ = await agent_tools.mention_groups(a, items, agent_tools.cutoff({"since_hours": 24}, 24), 15)
        counts = {g["space"]["id"]: len(g["messages"]) for g in groups}
        items = [{**s, "mention_count": counts[s["id"]]} for s in items if s["id"] in counts]
    items = sorted(items, key=lambda s: s["lastActivity"], reverse=True)
    response.headers["X-Total-Count"] = str(len(items))
    return items[offset: offset + limit] if limit else items[offset:]


@router.get("/mentions", response_model=list[MentionGroupOut],
            responses={**errors(409, 422, 502, 503), 200: {"description": "Successful Response", "headers": {
                "X-Checked-Spaces": {"description": "How many recently active spaces were searched.", "schema": {"type": "integer"}},
                "X-Failed-Spaces": {"description": "How many of them could not be read in time (Webex was busy).", "schema": {"type": "integer"}}}}},
            summary="Messages that mention me",
            description="Messages that @mention you in the last `hours` (default: one day), or between `start` and `end`, grouped by space, newest first. Webex itself finds them "
                        "(`mentionedPeople=me`), so nothing needs to know who you are. Searches the `max_spaces` (default 10) most recently "
                        "active group spaces. `@all` messages are not included.")
async def my_mentions(request: Request, response: Response, hours: float = Query(24, gt=0, le=336, description="How far back to look (default: one day)."),
                      start: str = Query("", description="Instead of `hours`: the start of a date range (ISO 8601, for example 2026-10-05T00:00:00Z)."),
                      end: str = Query("", description="The end of the date range (ISO 8601); empty means now. With `start`, at most 31 days."),
                      max_spaces: int = Query(10, ge=1, le=30, description="How many of the most recently active group spaces to search. Fewer is gentler on Webex.")):
    a = adapter(request)
    to = ""
    if start:
        try:
            start, to = agent_tools.parse_window(start, end)
        except ValueError as e:
            raise HTTPException(422, str(e)) from e
    else:
        start = agent_tools.cutoff({"since_hours": hours}, 24)
    try:
        groups, failed, checked = await agent_tools.mention_groups(a, await _spaces(a), start, max_spaces, end=to)
    except agent_tools.GatewayPaused as e:
        raise HTTPException(503, PAUSED) from e
    response.headers["X-Checked-Spaces"], response.headers["X-Failed-Spaces"] = str(checked), str(failed)
    return groups


@router.get("/spaces/{space_id}/messages", response_model=list[MessageOut], responses=errors(422, 501),
            summary="Messages in a space (paged)",
            description="One page of messages, **oldest to newest**. The first page is the newest `limit` messages. For the "
                        "next (older) page pass `before` = the `created` time of the oldest message you already have: it "
                        "continues exactly where the previous page stopped, with no overlap and no gap. A page shorter than "
                        "`limit` is the last one. `fresh=true` skips the short server-side cache (Refresh). "
                        "`mentions_only` returns only the messages that mention you (found by Webex).")
async def messages(space_id: str, request: Request, mentions_only: bool = False,
                   limit: int = Query(50, ge=1, le=200, description="Page size."),
                   before: str | None = Query(None, description="ISO 8601 time: only messages older than this."),
                   fresh: bool = Query(False, description="Bypass the short cache.")):
    if before:
        try:
            datetime.fromisoformat(before.replace("Z", "+00:00"))
        except ValueError:
            raise HTTPException(422, "`before` must be an ISO 8601 date-time, e.g. 2026-10-10T14:03:00.000Z") from None
    a = adapter(request)
    try:
        if mentions_only:  # Webex finds the messages that mention the user
            msgs = await a.raw_messages({"roomId": space_id, "mentionedPeople": "me", "max": limit, **({"before": before} if before else {})})
        else:
            msgs = await a.get_messages(space_id, limit, before, fresh)
    except NotImplementedError as e:
        raise HTTPException(501, str(e)) from e
    return msgs


@router.get("/spaces/{space_id}/threads/{parent_id}", response_model=ThreadOut, responses=errors(501, 502),
            summary="A thread: the parent message and its replies",
            description="`parent_id` is the `parentId` of a reply (or the id of any message that has replies). Replies are "
                        "oldest first. `fresh=true` skips the short cache.")
async def thread(space_id: str, parent_id: str, request: Request, fresh: bool = False):
    try:
        return await adapter(request).get_thread(space_id, parent_id, fresh)
    except NotImplementedError as e:
        raise HTTPException(501, str(e)) from e
    except RuntimeError as e:
        raise HTTPException(502, str(e)) from e


class SendIn(BaseModel):
    text: str
    confirm: bool = False
    parent_id: str | None = Field(None, description="Reply in this thread (the id of the thread's first message).")


@router.post("/spaces/{space_id}/messages", response_model=SendOut, responses=errors(502),
             summary="Send a message (write action)",
             description="Posts a message **as the connected Webex user**. Without `confirm: true` it returns 409 "
                         "with `{needs_confirmation: true}`.")
async def send(space_id: str, body: SendIn, request: Request):
    """WRITE: posts a message as the authenticated user. Requires confirm=true."""
    if not body.confirm:
        raise HTTPException(409, {"needs_confirmation": True, "action": "send_message", "space_id": space_id})
    try:
        return await adapter(request).send_message(space_id, body.text, body.parent_id)
    except (LookupError, RuntimeError) as e:
        raise HTTPException(502, str(e)) from e


class SummarizeIn(BaseModel):
    space_ids: list[str] | None = None  # default: all spaces with new activity


@router.post("/summaries", response_model=list[SummaryOut], responses=errors(503),
             summary="Summarize new messages",
             description="Summarizes messages after each space's cursor (or the given `space_ids`), saves the result and "
                         "advances the cursor only after success. Spaces that mention you come first. Needs the LLM key.")
async def summarize(body: SummarizeIn, request: Request):
    a = adapter(request)
    me = await _me(a)
    spaces_ = await _spaces(a)
    if body.space_ids:
        spaces_ = [s for s in spaces_ if s["id"] in body.space_ids]
    else:
        spaces_ = [s for s in spaces_ if summarizer.has_new(PLUGIN_ID, s)]
    sem = asyncio.Semaphore(3)

    async def one(s):
        async with sem:
            return await summarizer.summarize_space(a, s, me)

    res = [r for r in await asyncio.gather(*(one(s) for s in spaces_)) if r]
    return sorted(res, key=lambda r: not r["mentions_me"])  # mentions first


@router.get("/summaries", response_model=list[SummaryOut], summary="Stored summaries",
            description="Previously generated summaries, newest first. Filter with `space_id`.")
def stored(space_id: str | None = None, limit: int = 50):
    with SessionLocal() as db:
        q = db.query(Summary).filter(Summary.plugin_id == PLUGIN_ID)
        if space_id:
            q = q.filter(Summary.space_id == space_id)
        rows = q.order_by(Summary.id.desc()).limit(limit).all()
    return [{"id": r.id, "space_id": r.space_id, "space_title": r.space_title, "msg_count": r.msg_count,
             "mentions_me": r.mentions_me, "summary": r.summary, "created_at": r.created_at.isoformat()}
            for r in rows]
