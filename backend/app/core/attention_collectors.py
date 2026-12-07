"""What each integration contributes to the attention list. A collector returns items:
{ref, kind, title, detail, priority (0-100), signature, meta}. `signature` changes when there is new activity."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone

from . import cache
from .attention import Skip, register_collector, utcnow


# ---- "has anything changed?" -----------------------------------------------------------------------------------------
# Jira and GitHub are checked every few minutes. Most of the time nothing happened, so a small question is asked first and the full look
# (several searches) is only made when it says something changed, or when the last full look is older than FULL_EVERY (due dates move with
# the clock). The previous result is reused otherwise.
FULL_EVERY = timedelta(minutes=15)
_last_full: dict[str, tuple[datetime, list[dict]]] = {}


def reset_caches() -> None:
    _last_full.clear()
    _last_upcoming.clear()
    _meetings_cache.clear()


def _reuse(row_id: str) -> list[dict] | None:
    hit = _last_full.get(row_id)
    return [dict(i) for i in hit[1]] if hit and utcnow() - hit[0] < FULL_EVERY else None


def _remember(row_id: str, items: list[dict]) -> list[dict]:
    _last_full[row_id] = (utcnow(), [dict(i) for i in items])
    return items


# ---- Jira -----------------------------------------------------------------------------------------------------------
PRIORITY = {"highest": 80, "blocker": 85, "critical": 85, "high": 70, "medium": 50, "low": 40, "lowest": 35}
JIRA_QUERIES = (  # (kind, jql, limit)
    ("assigned", "assignee = currentUser() AND statusCategory != Done ORDER BY priority DESC, updated DESC", 25),
    ("due", "assignee = currentUser() AND statusCategory != Done AND duedate <= 3d ORDER BY duedate ASC", 15),
    ("blocked", "assignee = currentUser() AND statusCategory != Done AND flagged is not EMPTY", 15),
    ("watching", "watcher = currentUser() AND assignee != currentUser() AND statusCategory != Done AND updated >= -2d ORDER BY updated DESC", 10),
)


def _name(v) -> str:
    return (v.get("name") if isinstance(v, dict) else v) or ""


def jira_tool(mgr, plugin_id: str) -> str | None:
    names = {t["name"] for t in mgr.tools(plugin_id)}
    return next((n for n in ("jira_search", "searchJiraIssuesUsingJql") if n in names), None)


def _jira_issues(payload):
    if isinstance(payload, dict):
        if isinstance(payload.get("issues"), list):
            return payload["issues"]
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("issues"), list):
            return data["issues"]
    raise RuntimeError("unrecognized Jira search response: expected an issues list")


async def collect_jira(row, mgr) -> list[dict]:
    tool = jira_tool(mgr, row.id)
    if not tool:
        raise Skip("this Jira integration has no JQL search tool, so it is not scanned")
    cloud_id = ""
    if tool == "searchJiraIssuesUsingJql":
        cloud_id = (row.config.get("jira_cloud_id") or "").strip()
        if not cloud_id:
            raise RuntimeError("Set the Jira site URL or cloud ID in Admin > Integrations > Installed for this integration.")
    cache_id = f"{row.id}:{cloud_id}" if cloud_id else row.id
    prior = _last_full.get(cache_id)
    if prior and _reuse(cache_id) is not None:  # one small question: did any issue of mine change since the last full look?
        minutes = int((utcnow() - prior[0]).total_seconds() // 60) + 2
        jql = f"(assignee = currentUser() OR watcher = currentUser() OR reporter = currentUser()) AND updated >= -{minutes}m"
        args = {"jql": jql, "limit": 1, "fields": "updated"} if tool == "jira_search" else {"cloudId": cloud_id, "jql": jql, "maxResults": 1}
        res = await mgr.call_tool(row.id, tool, args)
        if not res["is_error"] and not _jira_issues(res["json"]):
            return _reuse(cache_id)
    merged: dict[str, dict] = {}
    for kind, jql, limit in JIRA_QUERIES:
        args = {"jql": jql, "limit": limit, "fields": "summary,status,priority,duedate,updated,assignee"} if tool == "jira_search" else {"cloudId": cloud_id, "jql": jql, "maxResults": limit}
        res = await mgr.call_tool(row.id, tool, args)
        if res["is_error"]:
            raise RuntimeError(res["text"][:200])
        for issue in _jira_issues(res["json"]):
            key = issue.get("key")
            if not key:
                continue
            f = issue.get("fields") or issue
            prio, status = _name(f.get("priority")), _name(f.get("status"))
            due_date = str(f.get("duedate") or "")[:10]  # every issue carries its due date (empty when it has none), whichever search found it
            score, reason = PRIORITY.get(prio.lower(), 50), None
            if kind == "due":
                due = str(f.get("duedate") or "")[:10]
                try:
                    overdue = date.fromisoformat(due) < datetime.utcnow().date()
                except ValueError:
                    overdue = False
                score, reason = (90, f"Overdue since {due}") if overdue else (75, f"Due {due}")
            elif kind == "blocked":
                score, reason = 85, "Flagged as blocked"
            elif kind == "watching":
                score, reason = 30, "Updated recently on an issue you watch"
            else:
                reason = f"Assigned to you · {status}" + (f" · {prio} priority" if prio else "")
            cur = merged.get(key)
            if cur:  # the same issue found by several searches: one item, the strongest reason first
                cur["reasons"].append(reason)
                cur["meta"]["due"] = cur["meta"].get("due") or due_date
                if score > cur["priority"]:
                    cur["priority"], cur["kind"] = score, kind
                continue
            merged[key] = {"ref": key, "kind": kind, "title": f"{key} {issue.get('summary') or f.get('summary') or ''}".strip(), "priority": score,
                           "reasons": [reason], "signature": str(f.get("updated") or issue.get("updated") or ""),
                           "activity_at": str(f.get("updated") or issue.get("updated") or ""),
                           "meta": {"issue_key": key, "url": issue.get("browse_url") or "", "status": status, "priority": prio, "due": due_date}}
    out = []
    for it in merged.values():
        reasons = list(dict.fromkeys(it.pop("reasons")))
        out.append({**it, "detail": " · ".join(reasons)})
    return _remember(cache_id, out)


# ---- Webex ----------------------------------------------------------------------------------------------------------
async def collect_webex(row, mgr) -> list[dict]:
    from app.integrations.webex.adapter import WebexAdapter
    from app.integrations.webex.agent_tools import attention_scan

    res = await attention_scan(WebexAdapter(row.id, mgr, row.config), row, {"since_hours": 48, "max_spaces": 10, "time_budget": 120})
    items = []
    for m in res["mentions"]:
        items.append({"ref": f"mention:{m['message_id']}", "kind": "mention", "priority": 80, "signature": m["message_id"], "activity_at": m["created"],
                      "title": f"{m['from']} mentioned you in {m['space']}", "detail": m["text"],
                      "meta": {"space_id": m["space_id"], "space": m["space"], "message_id": m["message_id"], "parent_id": m["parent_id"],
                               "from_email": m["from_email"]}})
    for d in res["direct_waiting"]:
        items.append({"ref": f"direct:{d['space_id']}", "kind": "direct", "priority": 70, "signature": d["created"], "activity_at": d["created"],
                      "title": f"{d['from']} is waiting for your reply", "detail": d["text"],
                      "meta": {"space_id": d["space_id"], "space": d["space"], "from_email": d["from_email"]}})
    for t in res["threads"]:
        items.append({"ref": f"thread:{t['thread_id']}", "kind": "thread", "priority": 60, "signature": t["created"], "activity_at": t["created"],
                      "title": f"{t['from']} replied in a thread you joined in {t['space']}", "detail": t["text"],
                      "meta": {"space_id": t["space_id"], "space": t["space"], "thread_id": t["thread_id"]}})
    return items


# ---- GitHub (the hub's bundled GitHub tools) -------------------------------------------------------------------------
GITHUB_TOOLS = ("github_my_pull_requests", "github_review_feedback", "github_pull_request_feedback")


def _pr_title(p: dict) -> str:
    return f"{p['repo']}#{p['number']} {p['title']}".strip()


def _where(f: dict) -> str:
    return f" ({f['file']}:{f['line']})" if f.get("file") and f.get("line") else f" ({f['file']})" if f.get("file") else ""


async def collect_github(row, mgr) -> list[dict]:
    """Reviews waiting on me, feedback others left on my open pull requests, and replies to my own review comments."""
    names = {t["name"] for t in mgr.tools(row.id)}
    if not set(GITHUB_TOOLS) <= names:
        raise Skip("this GitHub integration lacks the hub's pull request tools, so it is not scanned")
    prior = _last_full.get(row.id)
    if prior and "github_notifications" in names and _reuse(row.id) is not None:  # GitHub's own notifications: anything new since the last full look?
        since = (prior[0] - timedelta(minutes=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        res = await mgr.call_tool(row.id, "github_notifications", {"since": since, "limit": 1})
        if not res["is_error"] and (res["json"] if isinstance(res["json"], dict) else {}).get("count") == 0:
            return _reuse(row.id)

    async def call(tool, args):
        res = await mgr.call_tool(row.id, tool, args)
        if res["is_error"]:
            raise RuntimeError(res["text"][:200])
        return res["json"] if isinstance(res["json"], dict) else {}

    wanted, mine, by_me = await asyncio.gather(
        call("github_my_pull_requests", {"relation": "review_requested", "state": "open", "limit": 15}),
        call("github_review_feedback", {"scope": "on_my_prs", "state": "open", "max_prs": 10, "days": 3}),
        call("github_review_feedback", {"scope": "by_me", "state": "open", "max_prs": 6, "days": 14}))
    items = []
    for p in wanted.get("pull_requests", []):
        items.append({"ref": f"review:{p['repo']}#{p['number']}", "kind": "review", "priority": 75, "signature": p["updated_at"], "activity_at": p["updated_at"],
                      "title": _pr_title(p), "detail": f"Your review is requested · opened by {p['author']}",
                      "meta": {"url": p["url"], "repo": p["repo"], "number": p["number"]}})
    for r in mine.get("results", []):
        fb = r["feedback"]
        act = r.get("action") or {}
        changes = bool(act.get("blocking_reviewers")) or any(f.get("state") == "CHANGES_REQUESTED" for f in fb)
        todo = bool(act.get("required"))
        top = fb[0] if fb else {"at": act.get("since") or "", "by": "", "text": ""}
        who = ", ".join(act.get("people") or []) or top["by"]
        head = f"Action required: review comments given by {who}, address them. " if todo else ""
        items.append({"ref": f"feedback:{r['repo']}#{r['number']}", "kind": "feedback", "priority": 85 if changes or todo else 65,
                      "signature": top["at"], "activity_at": top["at"], "title": _pr_title(r),
                      "detail": head + (f"Latest from {top['by']}{_where(top)}: {top['text']}" if fb else "; ".join(act.get("reasons") or [])),
                      "meta": {"url": r["url"], "repo": r["repo"], "number": r["number"]}})
    # a reply after my last review comment on somebody else's pull request is waiting for me
    async def replied(r):
        mine_at = r["feedback"][0]["at"]
        res = await call("github_pull_request_feedback", {"repo": r["repo"], "number": r["number"], "exclude_by": "me", "max_items": 3})
        later = [f for f in res.get("feedback", []) if (f["at"] or "") > mine_at]
        return (r, later[0]) if later else None

    for hit in await asyncio.gather(*(replied(r) for r in by_me.get("results", [])), return_exceptions=True):
        if hit and not isinstance(hit, Exception):
            r, f = hit
            items.append({"ref": f"reply:{r['repo']}#{r['number']}", "kind": "reply", "priority": 70, "signature": f["at"], "activity_at": f["at"],
                          "title": _pr_title(r), "detail": f"{f['by']} wrote after your review{_where(f)}: {f['text']}",
                          "meta": {"url": r["url"], "repo": r["repo"], "number": r["number"]}})
    return _remember(row.id, items)


# ---- Webex meetings: a reminder just before one starts, and a notice when a new meeting shows up -------------------------------------
REMIND_MINUTES = 15  # a meeting that starts within this many minutes (or began in the last 5) is on the list
INVITE_DAYS = 14  # how far ahead new meetings are looked for
INVITE_EVERY = timedelta(minutes=10)  # the wide look is heavier than the reminder look, so it runs less often
INVITE_KEEP = timedelta(hours=24)  # a new meeting stays on the Attention list this long after it was first seen
KNOWN_KEY = "attn:meetings:{id}:known"  # the meetings already seen (id -> when); Redis, so it survives a hub restart but not a Redis wipe
_last_upcoming: dict[str, datetime] = {}
_meetings_cache: dict[str, dict[str, dict]] = {}  # the meetings of the last wide look: the details of the announced ones
BASELINE = "1970-01-01T00:00:00Z"  # "was already there when we first looked": never announced


def _stamp_now() -> str:
    return utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")


def _when(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.rstrip("Z"))


async def _list_meetings(mgr, row_id: str, frm: datetime, to: datetime, limit: int) -> list[dict]:
    from app.integrations.webex_meetings.router import LIST_TOOL, _meeting, _stamp

    res = await mgr.call_tool(row_id, LIST_TOOL, {"from": _stamp(frm), "to": _stamp(to), "max": limit, "includeParticipants": False})
    if res["is_error"]:
        raise RuntimeError(res["text"][:200])
    data = ((res["json"] if isinstance(res["json"], dict) else {}).get("data")) or {}
    return [_meeting(x) for x in data.get("meetings", [])]


def _invite_item(m: dict, first_seen: str) -> dict:
    when = m["start"].replace("T", " ")[:16] + " UTC"
    host = f" · host {m['host']['name']}" if m.get("host") and m["host"]["name"] else ""
    return {"ref": f"invite:{m['id']}", "kind": "invite", "priority": 60, "signature": m["id"], "activity_at": first_seen,
            "title": f"New meeting: {m['title'] or '(no title)'}", "detail": f"{when} · {m['duration_minutes']} min{host}", "meta": {"url": m["link"], "start": m["start"]}}


async def collect_meetings(row, mgr) -> list[dict]:
    """Meetings about to start (a reminder), and meetings that were scheduled since the last look (a notice). Two cheap list calls; nothing is
    sent to anybody."""
    from app.integrations.webex_meetings.router import LIST_TOOL

    if LIST_TOOL not in {t["name"] for t in mgr.tools(row.id)}:
        raise Skip("this Webex integration has no meetings list tool, so no reminders are made")
    now = datetime.utcnow().replace(tzinfo=timezone.utc)
    items = []
    for m in await _list_meetings(mgr, row.id, now - timedelta(minutes=5), now + timedelta(minutes=REMIND_MINUTES), 20):
        try:
            start = datetime.fromisoformat(m["start"].replace("Z", "+00:00"))
        except ValueError:
            continue
        mins = int((start - now).total_seconds() // 60)
        when = f"starts in {mins} min" if mins > 0 else "is starting now" if mins >= -1 else f"started {-mins} min ago"
        host = f" · host {m['host']['name']}" if m.get("host") and m["host"]["name"] else ""
        items.append({"ref": f"meeting:{m['id']}", "kind": "meeting", "priority": 75, "signature": m["start"], "activity_at": m["start"],
                      "title": f"Meeting {when}: {m['title'] or '(no title)'}", "detail": f"{m['duration_minutes']} min{host}",
                      "meta": {"url": m["link"], "start": m["start"]}})
    items += await _new_meetings(row, mgr, now)
    return items


async def _new_meetings(row, mgr, now: datetime) -> list[dict]:
    """The wide look (next INVITE_DAYS days), every INVITE_EVERY: a meeting we have not seen before is announced once (the first look only
    records what is already there). Announced ones stay on the list for INVITE_KEEP."""
    key = KNOWN_KEY.format(id=row.id)
    known = await cache.get_json(key)
    last = _last_upcoming.get(row.id)
    out: list[dict] = []
    cut = utcnow() - INVITE_KEEP
    recent = {k: v for k, v in (known or {}).items() if v != BASELINE and _when(v) > cut}  # between the wide looks: the recently announced ones stay
    if last is None or utcnow() - last >= INVITE_EVERY or known is None:
        _last_upcoming[row.id] = utcnow()
        upcoming = await _list_meetings(mgr, row.id, now, now + timedelta(days=INVITE_DAYS), 50)
        baseline = known is None
        merged = dict(known or {})
        for m in upcoming:
            if m["id"] not in merged:
                merged[m["id"]] = BASELINE if baseline else _stamp_now()
        ids = {m["id"] for m in upcoming}
        merged = {k: v for k, v in merged.items() if k in ids or (v != BASELINE and _when(v) > cut)}  # forget meetings that are gone
        await cache.set_json(key, merged, ttl=30 * 86400)
        by_id = {m["id"]: m for m in upcoming}
        recent = {k: v for k, v in merged.items() if v != BASELINE and k in by_id and _when(v) > cut}
        _meetings_cache[row.id] = by_id
    by_id = _meetings_cache.get(row.id, {})
    for mid, seen in sorted(recent.items(), key=lambda kv: kv[1], reverse=True):
        if mid in by_id:
            out.append(_invite_item(by_id[mid], seen))
    return out


register_collector(("jira", "atlassian"), collect_jira, fast=True)
register_collector(("github",), collect_github, fast=True)
register_collector(("meeting",), collect_meetings, fast=True)  # before "webex": Webex Meetings is not the messaging collector
register_collector(("webex",), collect_webex)
