"""GitHub pages: the repositories I am part of, pull requests I opened or took part in, and review comments (on my pull requests,
and mine on other people's). The data comes from the hub's bundled GitHub MCP server (github_* tools), so the same pages work for
github.com and for GitHub Enterprise Server: each connected copy of that integration gets its own set of pages.
Admin only: the GitHub token belongs to the administrator who connected it."""
import logging

from pydantic import Field
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from app.api.schemas import ADMIN_ONLY, Out, errors
from app.core import cache
from app.core.auth import require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/github", tags=["github"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)
TOOL = "github_my_pull_requests"
TTL = 60  # seconds a page's answer is reused; "fresh=true" skips it


class RepoOut(Out):
    name: str
    private: bool = False
    role: str = ""
    fork: bool = False
    archived: bool = False
    pushed_at: str | None = None
    url: str = ""
    description: str = ""


class ReposOut(Out):
    login: str = ""
    count: int = 0
    truncated: bool = False
    repositories: list[RepoOut] = []


class PullOut(Out):
    repo: str
    number: int
    title: str = ""
    author: str | None = None
    state: str = ""
    draft: bool = False
    updated_at: str = ""
    created_at: str = ""
    conversation_comments: int = 0
    url: str = ""
    my_role: list[str] = []


class PullsOut(Out):
    login: str = ""
    relation: str = ""
    state: str = ""
    count: int = 0
    pull_requests: list[PullOut] = []


class FeedbackOut(Out):
    kind: str = ""
    by: str | None = None
    at: str | None = None
    state: str | None = None
    file: str | None = None
    line: int | None = None
    reply: bool = False
    text: str = ""
    url: str = ""


class ActionOut(Out):
    required: bool = False
    people: list[str] = Field([], description="Who gave the review comments to address, most recent first.")
    reasons: list[str] = []
    blocking_reviewers: list[str] = []
    new_since_your_last_activity: int = 0
    since: str | None = None


class ReviewPrOut(Out):
    action: ActionOut | None = Field(None, description="Only for pull requests I opened. `required` is true when a reviewer's latest verdict is "
                                                       "changes requested, or someone wrote after my last reply or push (an estimate: GitHub "
                                                       "does not say whether a thread is resolved).")
    repo: str
    number: int
    title: str = ""
    author: str | None = None
    state: str = ""
    url: str = ""
    counts: dict = {}
    feedback: list[FeedbackOut] = []


class ReviewsOut(Out):
    login: str = ""
    scope: str = ""
    state: str = ""
    days: int = 0
    pull_requests_checked: int = 0
    pull_requests_with_feedback: int = 0
    could_not_read: int = 0
    results: list[ReviewPrOut] = []
    note: str = ""


def _plugin(request: Request, plugin: str | None):
    """The GitHub integration to use: the one asked for, else the first connected one that has the hub's GitHub tools."""
    reg, mgr = request.app.state.registry, request.app.state.manager
    for row in (r for r in reg.list_all() if plugin is None or r.id == plugin):
        if row.enabled and mgr.is_ready(row.id) and TOOL in {t["name"] for t in mgr.tools(row.id)}:
            return row, mgr
    if plugin:
        raise HTTPException(409, f"'{plugin}' is not a connected GitHub integration with the hub's GitHub tools")
    raise HTTPException(409, "No connected GitHub integration with the hub's GitHub tools was found. Add 'GitHub (my repositories and "
                             "pull requests)' under Admin → Integrations and make sure it is connected.")


async def _call(request: Request, plugin: str | None, tool: str, args: dict, fresh: bool) -> dict:
    row, mgr = _plugin(request, plugin)

    async def run() -> dict:
        res = await mgr.call_tool(row.id, tool, args)
        if res["is_error"]:
            raise HTTPException(502, f"GitHub said: {res['text'][:300]}")
        return res["json"] if isinstance(res["json"], dict) else {}

    if fresh:
        return await run()
    return await cache.cached(f"p:{row.id}:gh:{tool}:{sorted(args.items())}", run, TTL)


@router.get("/repositories", response_model=ReposOut, responses=errors(409, 502), summary="My GitHub repositories",
            description="**Admin.** Every repository the connected token's user is part of (owner, collaborator or through an organisation), "
                        "most recently pushed first, with their role. Archived ones only with `include_archived`. `plugin` picks the GitHub "
                        "integration when several are connected.")
async def repositories(request: Request, plugin: str | None = None, include_archived: bool = False, limit: int = Query(300, ge=1, le=1000),
                       fresh: bool = False):
    return await _call(request, plugin, "github_my_repositories", {"limit": limit, "include_archived": include_archived}, fresh)


@router.get("/pulls", response_model=PullsOut, responses=errors(409, 422, 502), summary="My GitHub pull requests",
            description="**Admin.** Pull requests by how I relate to them. `relation`: `contributed` (opened, reviewed or commented on), `authored`, "
                        "`reviewed`, `commented`, `review_requested`, `assigned`, `involved`. `state`: `open`, `closed`, `merged`, `all`. "
                        "Newest activity first.")
async def pulls(request: Request, plugin: str | None = None, relation: str = "contributed", state: str = "open",
                limit: int = Query(30, ge=1, le=100), fresh: bool = False):
    if relation not in ("contributed", "authored", "reviewed", "commented", "review_requested", "assigned", "involved"):
        raise HTTPException(422, "relation must be contributed, authored, reviewed, commented, review_requested, assigned or involved")
    if state not in ("open", "closed", "merged", "all"):
        raise HTTPException(422, "state must be open, closed, merged or all")
    return await _call(request, plugin, TOOL, {"relation": relation, "state": state, "limit": limit}, fresh)


@router.get("/reviews", response_model=ReviewsOut, responses=errors(409, 422, 502), summary="Review comments",
            description="**Admin.** `scope=on_my_prs`: what others wrote on pull requests I opened. `scope=by_me`: what I wrote on pull requests "
                        "somebody else opened. Only the last `days` days, newest first; GitHub does not say whether a thread is resolved.")
async def reviews(request: Request, plugin: str | None = None, scope: str = "on_my_prs", state: str = "open", days: int = Query(30, ge=1, le=365),
                  max_prs: int = Query(10, ge=1, le=25), fresh: bool = False):
    if scope not in ("on_my_prs", "by_me"):
        raise HTTPException(422, "scope must be on_my_prs or by_me")
    if state not in ("open", "closed", "merged", "all"):
        raise HTTPException(422, "state must be open, closed, merged or all")
    return await _call(request, plugin, "github_review_feedback", {"scope": scope, "state": state, "days": days, "max_prs": max_prs}, fresh)


# ---- one pull request as a conversation, with reply and resolve ---------------------------------------------------------------------
class MsgOut(Out):
    id: str = ""
    by: str = ""
    at: str = ""
    text: str = ""
    url: str = ""


class TimelineOut(Out):
    kind: str = Field(description="`comment`, `review` or `thread` (an inline review conversation with its replies).")
    id: str = ""
    by: str = ""
    at: str = ""
    last_at: str = ""
    text: str = ""
    url: str = ""
    state: str = Field("", description="Reviews: `APPROVED`, `CHANGES_REQUESTED`, `COMMENTED` or `DISMISSED`.")
    path: str = ""
    line: int | None = None
    outdated: bool = False
    resolved: bool = False
    resolved_by: str = ""
    diff: str = Field("", description="The last lines of the diff the thread is about.")
    needs_reply: bool = Field(False, description="Unresolved, and the last comment is not mine.")
    comments: list[MsgOut] = []


class PrInfoOut(Out):
    repo: str
    number: int
    id: str = ""
    title: str = ""
    body: str = ""
    url: str = ""
    author: str = ""
    state: str = Field("", description="`open`, `closed` or `merged`.")
    draft: bool = False
    base: str = ""
    head: str = ""
    additions: int = 0
    deletions: int = 0
    files: int = 0
    review_decision: str = Field("", description="`approved`, `changes_requested`, `review_required` or empty.")
    created_at: str = ""
    updated_at: str = ""
    labels: list[str] = []
    requested_reviewers: list[str] = []


class ConversationOut(Out):
    viewer: str = Field("", description="The GitHub user the token belongs to (the one who would post a reply).")
    pr: PrInfoOut
    counts: dict = {}
    timeline: list[TimelineOut] = []


class ThreadReplyIn(Out):
    thread_id: str
    body: str = Field(min_length=1, max_length=20000)
    confirm: bool = False


class ThreadResolveIn(Out):
    thread_id: str
    resolved: bool = True
    confirm: bool = False


class PrCommentIn(Out):
    repo: str
    number: int
    body: str = Field(min_length=1, max_length=20000)
    confirm: bool = False


class WriteDone(Out):
    ok: bool = True
    url: str = ""
    resolved: bool | None = None


def _need(action: str, **info):
    raise HTTPException(409, {"needs_confirmation": True, "action": action, **info})


@router.get("/pull", response_model=ConversationOut, responses=errors(409, 422, 502), summary="A pull request as a conversation",
            description="**Admin.** The pull request like GitHub's conversation tab: description, comments, reviews and every review thread with its "
                        "replies, whether each thread is resolved or outdated, and which need my reply. Chronological. Always live (not cached).")
async def pull(request: Request, repo: str, number: int = Query(ge=1), plugin: str | None = None):
    if repo.count("/") != 1:
        raise HTTPException(422, "repo must look like owner/name")
    return await _call(request, plugin, "github_pull_request_conversation", {"repo": repo, "number": number}, True)


@router.post("/pull/reply", response_model=WriteDone, responses=errors(409, 422, 502), summary="Reply in a review thread (write action)",
             description="**Admin.** Posts the reply as the connected GitHub user. Without `confirm: true` it answers 409 with `{needs_confirmation: true}`.")
async def reply(body: ThreadReplyIn, request: Request, plugin: str | None = None):
    if not body.confirm:
        _need("reply_to_review_thread", thread_id=body.thread_id)
    return await _call(request, plugin, "github_reply_to_review_thread", {"thread_id": body.thread_id, "body": body.body}, True)


@router.post("/pull/resolve", response_model=WriteDone, responses=errors(409, 422, 502), summary="Resolve or reopen a review thread (write action)",
             description="**Admin.** Marks the conversation resolved (`resolved: true`) or reopens it. Without `confirm: true` it answers 409.")
async def resolve(body: ThreadResolveIn, request: Request, plugin: str | None = None):
    if not body.confirm:
        _need("resolve_review_thread" if body.resolved else "reopen_review_thread", thread_id=body.thread_id)
    return await _call(request, plugin, "github_set_review_thread_resolved", {"thread_id": body.thread_id, "resolved": body.resolved}, True)


@router.post("/pull/comment", response_model=WriteDone, responses=errors(409, 422, 502), summary="Comment on a pull request (write action)",
             description="**Admin.** Adds a comment to the conversation of the pull request. Without `confirm: true` it answers 409.")
async def comment(body: PrCommentIn, request: Request, plugin: str | None = None):
    if body.repo.count("/") != 1:
        raise HTTPException(422, "repo must look like owner/name")
    if not body.confirm:
        _need("comment_on_pull_request", repo=body.repo, number=body.number)
    return await _call(request, plugin, "github_comment_on_pull_request", {"repo": body.repo, "number": body.number, "body": body.body}, True)
