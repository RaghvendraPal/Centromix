"""Webex tools implemented in the hub for the Webex agent. The Webex server cannot filter messages by date and has no read
state, so the hub does the paging, the time windows and the read markers, and hands the model compact, ready-to-summarise text.

  hub_webex_find_space   find a space by (part of) its name
  hub_webex_read_space   a space's messages over the last hours/days, as a transcript
  hub_webex_unread       conversations with messages newer than what was read in this hub, per space and by sender
  hub_webex_mark_read    record that spaces were read (call after summarising)
  hub_webex_attention    mentions, direct messages waiting for a reply, and threads waiting on the user
"""
import asyncio
import logging
from datetime import datetime, timedelta, timezone

from app.core import cache, native_tools
from app.core.db import SessionLocal

from .adapter import WebexAdapter
from .models import ReadMarker

log = logging.getLogger(__name__)
TEXT = 300  # characters kept per message
MAX_WINDOW_DAYS = 14
_sem = asyncio.Semaphore(3)  # at most this many spaces are read at once


async def gather_budget(coros, seconds: float) -> tuple[list, int]:
    """Run these together and return what finished within `seconds`: (results, how many failed or ran out of time)."""
    tasks = [asyncio.ensure_future(c) for c in coros]
    if not tasks:
        return [], 0
    done, pending = await asyncio.wait(tasks, timeout=seconds)
    for t in pending:
        t.cancel()
    results, failed = [], len(pending)
    for t in done:
        if t.exception():
            failed += 1
            log.info("a space could not be read: %s", str(t.exception())[:120])
        else:
            results.append(t.result())
    return results, failed


class GatewayPaused(RuntimeError):
    """Webex's MCP gateway has stopped serving us for a while ("circuit breaker is open" after repeated failures). Asking again
    only keeps it closed, so nothing retries this."""


async def retried(fn, tries: int = 3):
    """Webex's server now and then answers with a transient internal error under load: try again after a short pause."""
    for i in range(tries):
        try:
            return await fn()
        except GatewayPaused:
            raise
        except RuntimeError as e:
            if "circuit" in str(e).lower():
                raise GatewayPaused(str(e)) from e
            if i == tries - 1 or "capacity" not in str(e) and "gateway" not in str(e) and "timed out" not in str(e):
                raise
            await asyncio.sleep(1.0 * (i + 1))


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # same shape as Webex's `created`


def cutoff(args: dict, default_hours: float) -> str:
    """Start of the window asked for, never further back than MAX_WINDOW_DAYS."""
    if args.get("since_iso"):
        try:
            start = datetime.fromisoformat(str(args["since_iso"]).replace("Z", "+00:00"))
            start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        except ValueError:
            raise ValueError("since_iso must be an ISO 8601 date-time such as 2026-10-10T08:00:00Z") from None
    else:
        hours = float(args.get("since_hours") or 0) + 24 * float(args.get("since_days") or 0)
        start = now() - timedelta(hours=hours or default_hours)
    return iso(max(start, now() - timedelta(days=MAX_WINDOW_DAYS)))


def who(m: dict) -> str:
    return (m.get("personEmail") or "someone").split("@")[0]


def line(m: dict, limit: int = TEXT) -> str:
    text = " ".join((m.get("text") or "(no text: file or card)").split())
    when = datetime.fromisoformat(m["created"].replace("Z", "+00:00")).strftime("%b %d %H:%M") if m.get("created") else "?"
    return f"[{when}] {'↳ ' if m.get('parentId') else ''}{who(m)}: {text[:limit]}{'…' if len(text) > limit else ''}"


# ---- identity: Webex has no "who am I" tool ---------------------------------------------------------------------------
async def identity(a: WebexAdapter, row) -> dict:
    """{"emails": [...], "inferred": bool}. Taken from `config.agent.my_emails` when set, else inferred: the one address that
    is a member of all of the user's recent direct spaces is the user's own."""
    configured = [e.lower() for e in ((row.config or {}).get("agent") or {}).get("my_emails", [])]
    if configured:
        return {"emails": configured, "inferred": False}
    key = f"p:{a.plugin_id}:identity"
    hit = await cache.get_json(key)
    if hit is not None:
        return hit
    emails: list[str] = []
    try:
        emails = await asyncio.wait_for(_infer_emails(a), 90)
    except Exception as e:  # noqa: BLE001
        # a dropped connection or a timeout says nothing about who the user is: answer "unknown" now but do not remember it
        log.warning("could not infer the Webex identity: %s %s", type(e).__name__, str(e)[:160])
        return {"emails": [], "inferred": True}
    log.info("webex identity: %s", f"{len(emails)} address(es) inferred" if emails else "could not be inferred from the direct spaces")
    out = {"emails": emails, "inferred": True}
    await cache.set_json(key, out, 86400 if emails else 3600)
    return out


async def _infer_emails(a: WebexAdapter) -> list[str]:
    """The user's own address. First choice: the one address that is a member of all recent direct spaces. That needs the
    memberships permission; without it, the one sender who appears in most of the direct spaces is the user."""
    directs = sorted((s for s in await a.list_spaces() if s["type"] == "direct"), key=lambda s: s["lastActivity"], reverse=True)[:5]
    try:  # one quick probe first: a server that refuses memberships is not asked again for every space
        first = await asyncio.wait_for(a.members(directs[0]["id"]), 15) if directs else []
        sets = [{(m.get("personEmail") or "").lower() for m in first} - {""}]
        rest, _ = await gather_budget([a.members(s["id"]) for s in directs[1:3]], 25)
        sets += [{(m.get("personEmail") or "").lower() for m in r} - {""} for r in rest]
        log.info("webex identity: %d direct spaces checked, member address counts %s", len(sets), [len(x) for x in sets])
        if len(sets) >= 2:
            common = set.intersection(*sets)
            return sorted(common) if len(common) == 1 else []
    except Exception as e:  # noqa: BLE001
        log.info("webex identity: memberships are not available (%s), using message senders instead", type(e).__name__ + " " + str(e)[:60])

    async def senders(space):
        msgs = await retried(lambda: a.get_messages(space["id"], 30, None, False))
        return {(m["personEmail"] or "").lower() for m in msgs} - {""}

    parts, _ = await gather_budget([senders(s) for s in directs], 40)  # all together; whatever answers in time counts
    parts = [p for p in parts if p]
    seen: dict[str, int] = {}
    for p in parts:
        for e in p:
            seen[e] = seen.get(e, 0) + 1
    need = max(2, -(-len(parts) * 6 // 10))  # in at least 60% of the direct spaces that answered, and in two or more
    common = [e for e, n in seen.items() if n >= need]
    log.info("webex identity: sender frequency over %d direct spaces -> %d candidate(s)", len(parts), len(common))
    return common if len(common) == 1 else []


def is_me(m: dict, me: dict) -> bool:
    return bool(me["emails"]) and (m.get("personEmail") or "").lower() in me["emails"]


# ---- read markers -----------------------------------------------------------------------------------------------------
def markers(plugin_id: str) -> dict[str, str]:
    with SessionLocal() as db:
        return {r.space_id: r.read_at for r in db.query(ReadMarker).filter(ReadMarker.plugin_id == plugin_id).all()}


def set_markers(plugin_id: str, space_ids: list[str], at: str) -> None:
    with SessionLocal() as db:
        for sid in space_ids:
            row = db.get(ReadMarker, (plugin_id, sid)) or ReadMarker(plugin_id=plugin_id, space_id=sid, read_at=at)
            row.read_at = at
            db.add(row)
        db.commit()


# ---- reading ---------------------------------------------------------------------------------------------------------
async def read_since(a: WebexAdapter, space_id: str, start: str, max_messages: int) -> tuple[list[dict], bool]:
    """Messages of a space created at or after `start`, oldest first, newest-first paging. Second value: stopped at the cap."""
    msgs: list[dict] = []
    before = None
    while True:
        try:
            page = await retried(lambda: a.get_messages(space_id, 100, before, False))
        except NotImplementedError:  # a server without a cursor: only the newest page is reachable
            page = []
        if not page:
            break
        new = [m for m in page if m["created"] >= start]
        msgs = new + msgs
        if len(new) < len(page) or len(page) < 100:
            return msgs[-max_messages:], len(msgs) > max_messages
        if len(msgs) >= max_messages:
            return msgs[-max_messages:], True
        before = page[0]["created"]
    return msgs[-max_messages:], False


def match_spaces(spaces: list[dict], query: str) -> list[dict]:
    q = " ".join(query.lower().split())
    words = q.split()
    exact = [s for s in spaces if s["id"] == query or s["title"].lower() == q]
    if exact:
        return exact
    hits = [s for s in spaces if words and all(w in s["title"].lower() for w in words)]
    return sorted(hits, key=lambda s: s["lastActivity"], reverse=True)


async def pick_space(a: WebexAdapter, name: str) -> tuple[dict | None, dict | None]:
    """(space, None) or (None, error answer for the model)."""
    hits = match_spaces(await a.list_spaces(), name)
    if len(hits) == 1:
        return hits[0], None
    if not hits:
        return None, {"error": f"no space matches '{name}'"}
    return None, {"error": f"{len(hits)} spaces match '{name}': ask the user which one", "candidates": [
        {"id": s["id"], "title": s["title"], "type": s["type"], "lastActivity": s["lastActivity"]} for s in hits[:8]]}


async def attention_scan(a: WebexAdapter, row, args: dict) -> dict:
    """Mentions, direct messages waiting for a reply and threads waiting on the user; used by the chat tool and the background scan."""
    me = await identity(a, row)
    start = cutoff({"since_hours": args.get("since_hours")}, 48)
    cand = sorted((s for s in await a.list_spaces() if s["lastActivity"] >= start), key=lambda s: s["lastActivity"], reverse=True)
    top = cand[: min(int(args.get("max_spaces") or 15), 30)]

    async def one(s):
        async with _sem:
            msgs = [m for m in await retried(lambda: a.get_messages(s["id"], 40, None, False)) if m["created"] >= start]
            ment: list[dict] = []
            if s["type"] != "direct":
                try:
                    ment = [m for m in await retried(lambda: a.raw_messages({"roomId": s["id"], "mentionedPeople": "me", "max": 10})) if m["created"] >= start]
                except Exception as e:  # noqa: BLE001
                    log.info("mention lookup failed for a space: %s", e)
        out = {"mentions": [], "direct_waiting": [], "threads": []}
        for m in ment:
            if not is_me(m, me):
                out["mentions"].append({"space": s["title"], "space_id": s["id"], "message_id": m["id"], "parent_id": m["parentId"],
                                        "from": who(m), "from_email": m["personEmail"], "created": m["created"], "text": line(m)})
        if me["emails"] and msgs:
            last = max(msgs, key=lambda m: m["created"])
            if s["type"] == "direct" and not is_me(last, me):
                out["direct_waiting"].append({"space": s["title"], "space_id": s["id"], "from": who(last), "from_email": last["personEmail"],
                                              "created": last["created"], "text": line(last)})
            for pid in {m["parentId"] for m in msgs if m["parentId"]}:
                thread = [m for m in msgs if m["parentId"] == pid or m["id"] == pid]
                end = max(thread, key=lambda m: m["created"])
                if any(is_me(m, me) for m in thread) and not is_me(end, me):
                    out["threads"].append({"space": s["title"], "space_id": s["id"], "thread_id": pid, "from": who(end),
                                           "created": end["created"], "text": line(end)})
        return out

    res = {"mentions": [], "direct_waiting": [], "threads": []}
    parts, failed = await gather_budget([one(s) for s in top], float(args.get("time_budget") or 100))
    for part in parts:
        for k in res:
            res[k] += part[k]
    for k in res:
        res[k] = sorted(res[k], key=lambda x: x["created"], reverse=True)[:15]
    notes = [f"Looked at {len(top) - failed} of {len(cand)} spaces active since {start}."]
    if failed:
        notes.append(f"{failed} space(s) could not be read in time (Webex was busy); say so and offer to retry.")
    if not me["emails"]:
        notes.append("Could not tell which Webex account is the user's, so direct messages and threads were skipped; "
                     "mentions are still found. Set config.agent.my_emails on the Webex integration to fix this.")
    return {**res, "you": me["emails"], "failed_spaces": failed, "note": " ".join(notes)}


MAX_RANGE_DAYS = 31


def parse_window(start: str, end: str) -> tuple[str, str]:
    """An explicit date range (ISO 8601) as Webex-style UTC strings; the end may be empty (= now). At most MAX_RANGE_DAYS long, never in the future."""
    def one(text: str, label: str) -> datetime:
        try:
            d = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            raise ValueError(f"{label} must be an ISO 8601 date-time such as 2026-10-10T00:00:00Z") from None
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    a = one(start, "start")
    b = min(one(end, "end"), now()) if end else now()
    if a >= b:
        raise ValueError("start must be before end")
    if b - a > timedelta(days=MAX_RANGE_DAYS):
        raise ValueError(f"the range can be at most {MAX_RANGE_DAYS} days")
    return iso(a), iso(b)


async def mention_groups(a: WebexAdapter, spaces: list[dict], start: str, max_spaces: int = 10, budget: float = 90, end: str = "") -> tuple[list[dict], int, int]:
    """Messages that mention the user, per space, found by Webex itself (`mentionedPeople=me`), so no identity lookup is needed.
    Looks at the most recently active of `spaces` since `start`. Returns (groups newest first, spaces that failed or ran out of time,
    spaces checked). Group messages are oldest first."""
    cand = sorted((s for s in spaces if s["lastActivity"] >= start and s["type"] != "direct"), key=lambda s: s["lastActivity"], reverse=True)[:max_spaces]

    paused = {"hit": False}

    async def one(s):
        async with _sem:
            if paused["hit"]:  # the gateway has told us to stop: do not keep asking
                raise GatewayPaused("paused")
            args = {"roomId": s["id"], "mentionedPeople": "me", "max": 25, **({"before": end} if end else {})}
            try:
                msgs = await retried(lambda: a.raw_messages(args))
            except GatewayPaused:
                paused["hit"] = True
                raise
        return {"space": s, "messages": [m for m in msgs if start <= m["created"] and (not end or m["created"] <= end)]}

    parts, failed = await gather_budget([one(s) for s in cand], budget)
    if paused["hit"] and not parts:
        raise GatewayPaused("Webex's gateway paused our requests")
    groups = [g for g in parts if g["messages"]]
    groups.sort(key=lambda g: g["messages"][-1]["created"], reverse=True)
    return groups, failed, len(cand)


def spec(name, description, props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


def provider(row, mgr):
    a = WebexAdapter(row.id, mgr, row.config)

    async def find_space(args):
        hits = match_spaces(await a.list_spaces(), str(args.get("name", "")))
        return {"matches": [{"id": s["id"], "title": s["title"], "type": s["type"], "lastActivity": s["lastActivity"]} for s in hits[:8]],
                "total_matches": len(hits)}

    async def read_space(args):
        sp, err = await pick_space(a, str(args.get("space", "")))
        if err:
            return err
        start = cutoff(args, 24)
        cap = min(int(args.get("max_messages") or 300), 500)
        msgs, capped = await read_since(a, sp["id"], start, cap)
        lines, size = [], 0
        for m in reversed(msgs):  # keep the newest if the transcript has to be cut
            ln = line(m)
            if size + len(ln) > 20000:
                break
            lines.append(ln)
            size += len(ln)
        lines.reverse()
        return {"space": {"id": sp["id"], "title": sp["title"], "type": sp["type"]}, "since": start, "messages_in_window": len(msgs),
                "messages_shown": len(lines), "cut_short": capped or len(lines) < len(msgs), "transcript": lines}

    async def unread(args):
        me = await identity(a, row)
        default = cutoff({"since_hours": args.get("since_hours")}, 72)
        mk = markers(a.plugin_id)
        floor = iso(now() - timedelta(days=MAX_WINDOW_DAYS))
        cuts = {}
        for s in await a.list_spaces():
            c = max(mk.get(s["id"]) or default, floor)
            if s["lastActivity"] > c:
                cuts[s["id"]] = (s, c)
        cand = sorted(cuts.values(), key=lambda t: t[0]["lastActivity"], reverse=True)
        top = cand[: min(int(args.get("max_spaces") or 15), 40)]

        async def one(s, c):
            async with _sem:
                msgs, capped = await read_since(a, s["id"], c, 60)
            msgs = [m for m in msgs if not is_me(m, me) and m["created"] > c]
            return s, c, msgs, capped

        spaces, by_sender = [], {}
        parts, failed = await gather_budget([one(s, c) for s, c in top], float(args.get("time_budget") or 90))
        for s, c, msgs, capped in parts:
            if not msgs:
                continue
            senders: dict[str, int] = {}
            for m in msgs:
                senders[who(m)] = senders.get(who(m), 0) + 1
                e = by_sender.setdefault(who(m), {"sender": who(m), "unread": 0, "latest_at": "", "spaces": []})
                e["unread"] += 1
                e["latest_at"] = max(e["latest_at"], m["created"])
                if s["title"] not in e["spaces"]:
                    e["spaces"].append(s["title"])
            spaces.append({"id": s["id"], "title": s["title"], "type": s["type"], "unread": len(msgs), "at_least": capped, "since": c,
                           "senders": senders, "latest": [line(m, 200) for m in msgs[-6:]]})
        note = ("Unread = new since the last time spaces were read or summarised in this hub (default window "
                f"{int(args.get('since_hours') or 72)}h). Latest lines only: use hub_webex_read_space for a full transcript.")
        if failed:
            note += f" {failed} space(s) could not be read in time (Webex was busy); say so and offer to retry."
        return {"unread_spaces": spaces, "by_sender": sorted(by_sender.values(), key=lambda e: e["latest_at"], reverse=True)[:25],
                "checked_spaces": len(top), "candidate_spaces": len(cand), "failed_spaces": failed, "note": note}

    async def mark_read(args):
        ids = [str(i) for i in (args.get("space_ids") or [])]
        set_markers(a.plugin_id, ids, iso(now()))
        return {"marked_read": len(ids)}

    async def attention(args):
        return await attention_scan(a, row, args)

    T = native_tools.NativeTool
    s_str = {"type": "string"}
    window = {"since_hours": {"type": "number", "description": "Look back this many hours."},
              "since_days": {"type": "number", "description": "Look back this many days."},
              "since_iso": {"type": "string", "description": "Or an exact start time (ISO 8601)."}}
    return [
        T("hub_webex_find_space", "Find Webex spaces by part of their name. Use it before reading a named space.",
          {"type": "object", "properties": {"name": {**s_str, "description": "Part of the space title."}}, "required": ["name"]}, find_space),
        T("hub_webex_read_space", "Messages of one Webex space over a period (last hours or days) as a transcript, threads marked with ↳. "
          "`space` is a space id or its name.",
          {"type": "object", "properties": {"space": s_str, **window, "max_messages": {"type": "integer"}}, "required": ["space"]}, read_space),
        T("hub_webex_unread", "Spaces with messages newer than what was read or summarised in this hub, with counts per space and per sender "
          "and the latest lines. Excludes the user's own messages.",
          {"type": "object", "properties": {"since_hours": {"type": "number", "description": "Default window for spaces never read (72)."},
                                            "max_spaces": {"type": "integer"}}}, unread),
        T("hub_webex_mark_read", "Record that these spaces were read, so they are not reported as unread again. Only changes the hub's own marker.",
          {"type": "object", "properties": {"space_ids": {"type": "array", "items": s_str}}, "required": ["space_ids"]}, mark_read),
        T("hub_webex_attention", "Webex items that need the user: messages mentioning them, direct messages waiting for a reply, threads "
          "they took part in that someone else answered.",
          {"type": "object", "properties": {"since_hours": {"type": "number"}, "max_spaces": {"type": "integer"}}}, attention),
    ]


native_tools.register("webex", provider)
