"""Jira issues for the Issues page: a list of issue cards (description, acceptance criteria, people, due date, comments) and
a way to comment. Works with the mcp-atlassian tool set (jira_search, jira_search_fields, jira_get_issue, jira_add_comment).
Admin only: the Jira login belongs to the administrator who connected it."""
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.schemas import ADMIN_ONLY, Out, errors
from app.core import cache
from app.core.auth import require_admin

log = logging.getLogger(__name__)
router = APIRouter(prefix="/jira", tags=["jira"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)

SEARCH_TOOLS = ("jira_search",)
KEY = re.compile(r"^[A-Z][A-Z0-9_]+-\d+$")
BASE_FIELDS = "summary,description,status,priority,assignee,reporter,duedate,updated,created,labels,issuetype,comment"
ORDER = "ORDER BY updated DESC"  # newest activity first, always
VIEWS = {
    "assigned": f"assignee = currentUser() AND statusCategory != Done {ORDER}",
    "watching": f"watcher = currentUser() AND statusCategory != Done {ORDER}",
    "reported": f"reporter = currentUser() {ORDER}",
    "recent": f"(assignee = currentUser() OR reporter = currentUser() OR watcher = currentUser()) AND updated >= -14d {ORDER}",
}


class PersonOut(Out):
    name: str = ""
    email: str = ""


class CommentOut(Out):
    id: str = ""
    author: str = ""
    created: str = ""
    body: str = ""


class IssueOut(Out):
    key: str
    summary: str = ""
    url: str = Field("", description="Link to the issue in Jira.")
    status: str = ""
    status_category: str = Field("", description="`To Do`, `In Progress` or `Done` (Jira's own grouping).")
    issue_type: str = ""
    priority: str = ""
    assignee: PersonOut | None = None
    reporter: PersonOut | None = None
    due: str = Field("", description="Due date, `YYYY-MM-DD`, empty when the issue has none.")
    updated: str = ""
    created: str = ""
    labels: list[str] = []
    description: str = ""
    acceptance_criteria: str = Field("", description="From the Acceptance Criteria field, else the section of that name in the description.")
    scrum_team: str = Field("", description="The Scrum Team field (else Team); empty when the issue has none.")
    comments: list[CommentOut] = Field([], description="Newest first.")
    comment_count: int = 0


class IssuesOut(Out):
    issues: list[IssueOut]
    next_page_token: str = ""
    total: int = 0
    jql: str = Field("", description="The search that was run.")


class CommentIn(BaseModel):
    body: str = Field(min_length=1, max_length=30000)
    confirm: bool = False


class CommentPosted(Out):
    ok: bool = True
    issue: IssueOut


def _plugin(request: Request, plugin: str | None):
    """The Jira integration to use: the one asked for, else the first connected one that can run JQL searches."""
    reg, mgr = request.app.state.registry, request.app.state.manager
    rows = [r for r in reg.list_all() if (plugin is None or r.id == plugin)]
    for row in rows:
        names = {t["name"] for t in mgr.tools(row.id)}
        if row.enabled and mgr.is_ready(row.id) and "jira_search" in names:
            return row, mgr
    if plugin:
        raise HTTPException(409, f"'{plugin}' is not a connected Jira integration with the tools this page needs (jira_search)")
    raise HTTPException(409, "No connected Jira integration with the full tool set was found. Add 'Jira & Confluence (full tool set)' "
                             "under Admin → Integrations and make sure it is connected.")


async def _call(mgr, row, tool: str, args: dict) -> dict:
    res = await mgr.call_tool(row.id, tool, args)
    if res["is_error"]:
        raise HTTPException(502, f"Jira said: {res['text'][:300]}")
    return res["json"] if isinstance(res["json"], dict) else {}


async def _fields(mgr, row) -> dict[str, str]:
    """Ids of this Jira's custom fields we show: {"ac": Acceptance Criteria, "team": Scrum Team (else Team)}. Missing ones are left out."""
    async def find():
        async def lookup(keyword: str) -> list[dict]:
            res = await mgr.call_tool(row.id, "jira_search_fields", {"keyword": keyword, "limit": 10})
            return res["json"] if isinstance(res["json"], list) else []

        def pick(fields: list[dict], *names: str) -> str:
            for want in names:  # exact name first, in the order of preference
                hit = next((f for f in fields if (f.get("name") or "").strip().lower() == want and f.get("custom")), None)
                if hit:
                    return hit["id"]
            return ""

        out = {}
        ac = pick(await lookup("acceptance criteria"), "acceptance criteria")
        if ac:
            out["ac"] = ac
        teams = await lookup("team")
        team = pick(teams, "scrum team", "team")
        if team:
            out["team"] = team
        return out

    try:
        return await cache.cached(f"p:{row.id}:jira_fields", find, 86400)
    except Exception as e:  # noqa: BLE001  (cosmetic: the page works without them)
        log.info("could not look up the Jira custom fields: %s", e)
        return {}


def adf_text(node, depth: int = 0) -> str:
    """Atlassian rich text (ADF: paragraphs, lists, headings, links, mentions, tables, attachments) as readable plain text."""
    if isinstance(node, list):
        return "".join(adf_text(n, depth) for n in node)
    if not isinstance(node, dict):
        return ""
    t, kids, attrs = node.get("type"), node.get("content") or [], node.get("attrs") or {}
    if t == "text":
        return node.get("text") or ""
    if t == "hardBreak":
        return "\n"
    if t in ("inlineCard", "blockCard", "embedCard"):
        return attrs.get("url") or ""
    if t == "mention":
        return attrs.get("text") or "@someone"
    if t == "emoji":
        return attrs.get("text") or attrs.get("shortName") or ""
    if t in ("status",):
        return attrs.get("text") or ""
    if t == "date":
        return str(attrs.get("timestamp") or "")
    if t in ("media", "mediaInline", "file"):
        return f"[attachment{': ' + attrs['alt'] if attrs.get('alt') else ''}]"
    if t in ("bulletList", "orderedList"):
        lines = []
        for n, item in enumerate((k for k in kids if k.get("type") == "listItem"), int(attrs.get("order") or 1)):
            body = adf_text(item.get("content") or [], depth + 1).strip("\n")
            first, _, rest = body.partition("\n")
            mark = f"{n}. " if t == "orderedList" else "• "
            lines.append("  " * depth + mark + first + (("\n" + rest) if rest else ""))
        return "\n".join(lines) + "\n"
    if t == "codeBlock":
        return adf_text(kids).strip("\n") + "\n"
    if t == "table":
        rows = [" | ".join(" ".join(adf_text(c.get("content") or []).split()) for c in r.get("content") or []) for r in kids]
        return "\n".join(rows) + "\n"
    body = adf_text(kids, depth)
    if t in ("paragraph", "heading", "blockquote", "panel", "listItem", "tableCell", "tableHeader", "tableRow", "mediaSingle", "mediaGroup", "rule"):
        return body.rstrip("\n") + "\n"
    return body  # doc and anything unknown: the text inside


def _text(v) -> str:
    """A custom field value as text: rich text (ADF), an option, a team object, a list of those, or plain text."""
    if isinstance(v, dict):
        if v.get("type") == "doc":
            return tidy(adf_text(v))
        inner = v.get("value")
        if isinstance(inner, (dict, list)):
            return _text(inner)
        return str(inner or v.get("name") or v.get("title") or v.get("displayName") or "")
    if isinstance(v, list):
        return ", ".join(x for x in (_text(i) for i in v) if x)
    return str(v or "")


def tidy(text: str) -> str:
    """Remove the line breaks the Jira conversion leaves around inline links: a line that is only punctuation, a lone issue key or
    an opening "(http..." belongs to the line before it. Blank lines (paragraph breaks) stay."""
    out: list[str] = []
    for ln in (text or "").replace("\r\n", "\n").split("\n"):
        bit = ln.strip()
        glue = bool(bit) and bool(out) and out[-1].strip() != "" and (
            re.fullmatch(r"[.,;:)\]]+", bit) or re.fullmatch(r"[A-Z][A-Z0-9_]+-\d+", bit) or bit.startswith("(http"))
        if glue:
            sep = "" if re.fullmatch(r"[.,;:)\]]+", bit) else " "
            out[-1] = out[-1].rstrip() + sep + bit
        else:
            out.append(ln.rstrip())
    return "\n".join(out).strip()


ZONES = {"IST": 5.5, "UTC": 0, "GMT": 0, "Z": 0, "EST": -5, "EDT": -4, "CST": -6, "CDT": -5, "MST": -7, "MDT": -6, "PST": -8, "PDT": -7,
         "CET": 1, "CEST": 2, "BST": 1, "SGT": 8, "JST": 9, "AEST": 10, "AEDT": 11}  # IST is read as India Standard Time
_TS = re.compile(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?\s*(Z|[A-Za-z]{2,4}|[+-]\d{2}:?\d{2})?$")


def iso(ts: str) -> str:
    """Jira timestamps come in several shapes ("2026-10-09 21:41:16 IST", "2026-10-10T09:00:00.000+0000"): one ISO 8601 UTC value,
    or the original text when it cannot be read (the page then shows it as it is)."""
    m = _TS.match((ts or "").strip())
    if not m:
        return ts or ""
    date_, hh, mm, ss, zone = m.groups()
    hours = 0.0
    if zone and re.fullmatch(r"[+-]\d{2}:?\d{2}", zone):
        z = zone.replace(":", "")
        hours = (1 if z[0] == "+" else -1) * (int(z[1:3]) + int(z[3:5]) / 60)
    elif zone:
        if zone.upper() not in ZONES:
            return ts
        hours = ZONES[zone.upper()]
    from datetime import datetime, timedelta, timezone
    local = datetime.fromisoformat(f"{date_}T{hh}:{mm}:{ss or '00'}")
    return (local - timedelta(hours=hours)).replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


EMAIL = re.compile(r"^[^@\s\"]+@[^@\s\"]+\.[^@\s\"]+$")


async def _account(mgr, row, email: str) -> str:
    """The Jira account id of this email. Jira's JQL cannot take an email, so it is looked up first."""
    if not EMAIL.match(email):
        raise HTTPException(422, "that does not look like an email address")

    async def find():
        res = await mgr.call_tool(row.id, "jira_get_user_profile", {"user_identifier": email})
        user = (res["json"] or {}).get("user") if isinstance(res["json"], dict) else None
        return (user or {}).get("account_id") or ""

    try:
        found = await cache.cached(f"p:{row.id}:acct:{email.lower()}", find, 3600)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Jira could not look that email up: {str(e)[:200]}") from e
    if not found:
        raise HTTPException(422, f"No Jira user was found for {email}. Jira hides the email of people who keep it private; "
                                 f"try their name in the search box with the 'custom' view instead.")
    return found


def _person(p) -> dict | None:
    if not isinstance(p, dict):
        return None
    return {"name": p.get("display_name") or p.get("name") or "", "email": p.get("email") or ""}


def _from_description(text: str) -> str:
    """The "Acceptance Criteria" section of a description: from its heading to the next heading."""
    lines = (text or "").splitlines()
    head = re.compile(r"^\s*(?:h\d\.\s*|#{1,6}\s*|\*\*|\*|_)?\s*acceptance criteria\b[\s:*_]*$", re.I)
    other = re.compile(r"^\s*(?:h\d\.\s+\S|#{1,6}\s+\S|\*\*[^*]+\*\*\s*:?\s*$)")
    for i, ln in enumerate(lines):
        if head.match(ln):
            body = []
            for nxt in lines[i + 1:]:
                if other.match(nxt):
                    break
                body.append(nxt)
            return "\n".join(body).strip()
    return ""


def _issue(raw: dict, fields: dict[str, str]) -> dict:
    st = raw.get("status") if isinstance(raw.get("status"), dict) else {}
    ac = _text(raw.get(fields["ac"])) if fields.get("ac") else ""
    team = _text(raw.get(fields["team"])) if fields.get("team") else ""
    comments = sorted(({"id": str(c.get("id") or ""), "author": (c.get("author") or {}).get("display_name") or (c.get("author") or {}).get("name") or "",
                        "created": iso(c.get("created") or ""), "body": tidy(_text(c.get("body")) if isinstance(c.get("body"), dict) else (c.get("body") or ""))}
                       for c in raw.get("comments") or []),
                      key=lambda c: c["created"], reverse=True)
    desc = tidy(_text(raw.get("description")) if isinstance(raw.get("description"), dict) else (raw.get("description") or ""))
    return {"key": raw.get("key", ""), "summary": raw.get("summary") or "", "url": raw.get("browse_url") or "",
            "status": st.get("name") or "", "status_category": st.get("category") or "",
            "issue_type": (raw.get("issue_type") or {}).get("name") or "", "priority": (raw.get("priority") or {}).get("name") or "",
            "assignee": _person(raw.get("assignee")), "reporter": _person(raw.get("reporter")),
            "due": str(raw.get("duedate") or "")[:10], "updated": iso(raw.get("updated") or ""), "created": iso(raw.get("created") or ""),
            "labels": [str(x) for x in raw.get("labels") or []], "description": desc,
            "acceptance_criteria": ac.strip() or _from_description(desc), "scrum_team": team.strip(), "comments": comments, "comment_count": len(comments)}


def build_jql(view: str, q: str, jql: str, account: str = "", include_done: bool = False) -> str:
    if view == "assignee":
        if not account:
            raise HTTPException(422, "give an email address for this view")
        done = "" if include_done else " AND statusCategory != Done"
        base = f'assignee = "{account}"{done} {ORDER}'
    elif view == "custom":
        if not jql.strip():
            raise HTTPException(422, "enter a JQL query for the custom view")
        base = jql.strip()
        return base if re.search(r"\border\s+by\b", base, re.I) else f"{base} {ORDER}"
    elif view in VIEWS:
        base = VIEWS[view]
    else:
        raise HTTPException(422, f"unknown view '{view}'")
    if q.strip():
        text = q.strip().replace("\\", "\\\\").replace('"', '\\"')
        head, _, order = base.rpartition(" ORDER BY ")
        base = f'({head}) AND text ~ "{text}" ORDER BY {order}'
    return base


@router.get("/issues", response_model=IssuesOut, responses=errors(409, 422, 502), summary="Jira issues",
            description="**Admin.** Issues as cards' worth of detail: description, acceptance criteria, assignee, due date and comments. "
                        "`view` is `assigned`, `watching`, `reported`, `recent` or `custom` (then give `jql`); give an `email` to list the issues "
                        "assigned to that person instead (`include_done` adds closed ones). `q` narrows by text. Always "
                        "newest activity first. Use `page_token` from the previous answer for more.")
async def issues(request: Request, view: str = "assigned", q: str = "", jql: str = "", email: str = "", include_done: bool = False,
                 plugin: str | None = None, limit: int = Query(20, ge=1, le=50), page_token: str = ""):
    row, mgr = _plugin(request, plugin)
    if email.strip():  # issues assigned to somebody else: look the person up first
        view = "assignee"
    query = build_jql(view, q, jql, await _account(mgr, row, email.strip()) if view == "assignee" else "", include_done)
    ac = await _fields(mgr, row)
    args = {"jql": query, "limit": limit, "fields": BASE_FIELDS + "".join(f",{v}" for v in ac.values())}
    if page_token:
        args["page_token"] = page_token
    data = await _call(mgr, row, "jira_search", args)
    return {"issues": [_issue(i, ac) for i in data.get("issues", [])], "next_page_token": data.get("next_page_token") or "",
            "total": max(int(data.get("total") or 0), 0), "jql": query}  # Jira Cloud reports -1 when it does not count


@router.get("/issues/{key}", response_model=IssueOut, responses=errors(409, 422, 502), summary="One Jira issue",
            description="**Admin.** The issue with its description, acceptance criteria and up to 50 comments, newest first.")
async def issue(key: str, request: Request, plugin: str | None = None):
    if not KEY.match(key):
        raise HTTPException(422, "that is not an issue key (expected something like ABC-123)")
    row, mgr = _plugin(request, plugin)
    ac = await _fields(mgr, row)
    data = await _call(mgr, row, "jira_get_issue", {"issue_key": key, "comment_limit": 50, "fields": BASE_FIELDS + "".join(f",{v}" for v in ac.values())})
    return _issue(data, ac)


@router.post("/issues/{key}/comments", response_model=CommentPosted, responses=errors(409, 422, 502), summary="Comment on an issue (write action)",
             description="**Admin.** Posts the comment as the connected Jira user. Without `confirm: true` it answers 409 with "
                         "`{needs_confirmation: true}`. Returns the refreshed issue.")
async def comment(key: str, body: CommentIn, request: Request, plugin: str | None = None):
    if not KEY.match(key):
        raise HTTPException(422, "that is not an issue key (expected something like ABC-123)")
    if not body.confirm:
        raise HTTPException(409, {"needs_confirmation": True, "action": "add_comment", "issue_key": key})
    row, mgr = _plugin(request, plugin)
    await _call(mgr, row, "jira_add_comment", {"issue_key": key, "body": body.body})
    ac = await _fields(mgr, row)
    fresh = await _call(mgr, row, "jira_get_issue", {"issue_key": key, "comment_limit": 50, "fields": BASE_FIELDS + "".join(f",{v}" for v in ac.values())})
    return {"ok": True, "issue": _issue(fresh, ac)}
