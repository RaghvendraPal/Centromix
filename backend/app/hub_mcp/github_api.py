"""GitHub / GitHub Enterprise Server queries for the bundled GitHub MCP server (see github.py). Read-only, compact output.

The questions this answers: which repositories am I part of, which pull requests are mine or ones I took part in, what review
feedback did my pull requests get, and what did I say on other people's pull requests."""
import asyncio
import re
from datetime import datetime, timedelta, timezone

import httpx

TEXT = 500  # characters kept per comment
RELATIONS = {"authored": "author", "reviewed": "reviewed-by", "commented": "commenter", "review_requested": "review-requested",
             "assigned": "assignee", "involved": "involves"}
CONTRIBUTED = ("authored", "reviewed", "commented")  # "took part in": wrote it, reviewed it or commented on it
STATES = {"open": "is:open", "closed": "is:closed", "merged": "is:merged", "all": ""}


class GitHubError(RuntimeError):
    pass


def clip(text: str | None, n: int = TEXT) -> str:
    t = " ".join((text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def _login(x: dict) -> str:
    return ((x.get("user") or {}).get("login") or "").lower()


def action_needed(me: str, author: str | None, reviews: list, inline: list, convo: list, commits: list) -> dict | None:
    """Does a pull request I opened need me to act? Only for my own pull requests (None otherwise). Yes when a reviewer's latest verdict
    is "changes requested" (GitHub keeps blocking the merge until they re-review), or when someone else wrote something after my
    latest reply or push. GitHub's REST API does not say whether a thread is resolved, so this is a close estimate, not a certainty."""
    if (author or "").lower() != me.lower():
        return None
    mine = me.lower()
    stamps = [r.get("submitted_at") or "" for r in reviews if _login(r) == mine]
    stamps += [c["created_at"] for c in (*inline, *convo) if _login(c) == mine]
    for c in commits:  # my pushes after a review usually answer it
        cm = c.get("commit") or {}
        stamps.append((cm.get("committer") or {}).get("date") or (cm.get("author") or {}).get("date") or "")
    since = max([x for x in stamps if x], default="")
    latest: dict[str, tuple[str, str]] = {}  # reviewer -> (when, verdict): their last approval or request for changes
    for r in sorted(reviews, key=lambda r: r.get("submitted_at") or ""):
        if _login(r) not in ("", mine) and r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[_login(r)] = (r.get("submitted_at") or "", r["state"])
    blocking = sorted(u for u, (_, st) in latest.items() if st == "CHANGES_REQUESTED")
    newer = [x for x in (*[r for r in reviews if r.get("body")], *inline, *convo)
             if _login(x) not in ("", mine) and (x.get("submitted_at") or x.get("created_at") or "") > since]
    shown = {_login(x): (x.get("user") or {}).get("login") for x in (*newer, *[r for r in reviews if _login(r) in blocking])}  # real-case names
    people = [shown[k] for k in sorted(shown, key=lambda k: max((x.get("submitted_at") or x.get("created_at") or "") for x in (*newer, *reviews) if _login(x) == k), reverse=True)]
    reasons = []
    if blocking:
        reasons.append("Changes requested by " + ", ".join(blocking))
    if newer:
        reasons.append(f"{len(newer)} new comment(s) since your last reply or push")
    return {"required": bool(reasons), "people": people, "reasons": reasons, "blocking_reviewers": blocking,
            "new_since_your_last_activity": len(newer), "since": since or None}


BODY = 4000  # characters kept of a description or a comment on the conversation view
GQL_PR = """query($owner:String!,$name:String!,$number:Int!){
 viewer{login}
 repository(owner:$owner,name:$name){ pullRequest(number:$number){
  id number title body url state isDraft merged createdAt updatedAt baseRefName headRefName additions deletions changedFiles reviewDecision
  author{login}
  labels(first:20){nodes{name color}}
  reviewRequests(first:20){nodes{requestedReviewer{... on User{login} ... on Team{name}}}}
  comments(first:100){nodes{id body createdAt url author{login}}}
  reviews(first:100){nodes{id state body createdAt url author{login}}}
  reviewThreads(first:100){nodes{id isResolved isOutdated path line originalLine startLine diffSide resolvedBy{login}
    comments(first:100){nodes{id body createdAt url diffHunk author{login}}}}}
 }}}"""
GQL_REPLY = "mutation($id:ID!,$body:String!){addPullRequestReviewThreadReply(input:{pullRequestReviewThreadId:$id,body:$body}){comment{id url}}}"
GQL_RESOLVE = "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{id isResolved}}}"
GQL_UNRESOLVE = "mutation($id:ID!){unresolveReviewThread(input:{threadId:$id}){thread{id isResolved}}}"


def tidy(s: str | None) -> str:
    """GitHub text without the noise: hidden `<!-- ... -->` template notes are dropped, trailing spaces removed, and a run of blank lines
    becomes one blank line (none at the start or the end)."""
    s = re.sub(r"<!--.*?-->", "", s or "", flags=re.S).replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    for line in (ln.rstrip() for ln in s.split("\n")):
        if line:
            out.append(line)
        elif out and out[-1] != "":
            out.append("")
    return "\n".join(out).strip()


def text(s: str | None, n: int = BODY) -> str:
    """A description or comment, tidied (see `tidy`) and cut at `n` characters."""
    t = tidy(s)
    return t if len(t) <= n else t[: n - 1] + "…"


def html_url(api_url: str) -> str:
    """https://api.github.com/repos/o/r/pulls/7 -> https://github.com/o/r/pull/7 (Enterprise: https://host/api/v3/repos/... -> https://host/o/r/pull/7)."""
    if not api_url:
        return ""
    u = re.sub(r"^(https://[^/]+)/api/v3/repos/", r"\1/", api_url)
    u = re.sub(r"^https://api\.github\.com/repos/", "https://github.com/", u)
    return re.sub(r"/pulls/(\d+)", r"/pull/\1", u)


def graphql_url(base_url: str) -> str:
    """github.com: https://api.github.com -> /graphql. Enterprise Server: https://host/api/v3 -> https://host/api/graphql."""
    b = str(base_url).rstrip("/")
    return b[: -len("/v3")] + "/graphql" if b.endswith("/api/v3") else b + "/graphql"


class GitHub:
    def __init__(self, client: httpx.AsyncClient):
        self.http = client
        self._login: str | None = None
        self._sem = asyncio.Semaphore(5)

    async def get(self, path: str, params: dict | None = None):
        r = await self.http.get(path, params=params)
        self._check(r)
        return r.json()

    @staticmethod
    def _check(r: httpx.Response) -> None:
        if r.status_code < 400:
            return
        msg = ""
        try:
            msg = r.json().get("message", "")
        except Exception:  # noqa: BLE001
            msg = r.text[:120]
        if r.status_code == 401:
            raise GitHubError("GitHub rejected the token (401). Check GITHUB_TOKEN and that it has not expired.")
        if r.status_code == 403 and "rate limit" in msg.lower():
            raise GitHubError("GitHub rate limit reached. Try again later.")
        if r.status_code == 403:
            raise GitHubError(f"GitHub refused (403): {msg}. The token may lack a scope, or the organisation needs it authorised (SSO).")
        if r.status_code == 404:
            raise GitHubError(f"Not found (404): {msg}")
        raise GitHubError(f"GitHub error {r.status_code}: {msg}")

    async def paged(self, path: str, params: dict | None = None, limit: int = 200) -> list:
        """Follow the Link header until `limit` items are collected."""
        out: list = []
        url: str | None = path
        q = {**(params or {}), "per_page": min(100, limit)}
        while url and len(out) < limit:
            r = await self.http.get(url, params=q if url == path else None)
            self._check(r)
            data = r.json()
            out += data["items"] if isinstance(data, dict) and "items" in data else data
            url = r.links.get("next", {}).get("url")
        return out[:limit]

    async def me(self) -> str:
        if not self._login:
            self._login = (await self.get("/user"))["login"]
        return self._login

    # ---- tools ---------------------------------------------------------------------------------------------------

    async def whoami(self) -> dict:
        u = await self.get("/user")
        self._login = u["login"]
        return {"login": u["login"], "name": u.get("name"), "email": u.get("email"), "url": u.get("html_url")}

    async def repositories(self, limit: int = 300, include_archived: bool = False,
                           affiliation: str = "owner,collaborator,organization_member") -> dict:
        """Every repository the user can access through ownership, collaboration or an organisation, most recently pushed first."""
        raw = await self.paged("/user/repos", {"affiliation": affiliation, "sort": "pushed", "direction": "desc"}, limit)
        repos = []
        for r in raw:
            if r.get("archived") and not include_archived:
                continue
            p = r.get("permissions") or {}
            role = r.get("role_name") or next((k for k in ("admin", "maintain", "push", "triage", "pull") if p.get(k)), "")
            repos.append({"name": r["full_name"], "private": r["private"], "role": {"push": "write", "pull": "read"}.get(role, role),
                          "fork": r.get("fork", False), "archived": r.get("archived", False), "pushed_at": r.get("pushed_at"),
                          "url": r["html_url"], "description": clip(r.get("description"), 120)})
        return {"login": await self.me(), "count": len(repos), "truncated": len(raw) >= limit, "repositories": repos}

    async def pull_requests(self, relation: str = "contributed", state: str = "open", limit: int = 30) -> dict:
        """Pull requests by how the user relates to them: authored, reviewed, commented, review_requested, assigned,
        involved, or contributed (authored + reviewed + commented). Newest activity first."""
        if relation not in RELATIONS and relation != "contributed":
            raise GitHubError(f"relation must be one of: {', '.join([*RELATIONS, 'contributed'])}")
        if state not in STATES:
            raise GitHubError(f"state must be one of: {', '.join(STATES)}")
        me = await self.me()
        rels = CONTRIBUTED if relation == "contributed" else (relation,)

        async def one(rel: str):
            q = f"is:pr {STATES[state]} {RELATIONS[rel]}:{me} archived:false".replace("  ", " ")
            return rel, await self.paged("/search/issues", {"q": q, "sort": "updated", "order": "desc"}, limit)

        merged: dict[tuple, dict] = {}
        for rel, items in await asyncio.gather(*(one(r) for r in rels)):
            for i in items:
                repo = i["repository_url"].split("/repos/")[-1]
                m = merged.setdefault((repo, i["number"]), {
                    "repo": repo, "number": i["number"], "title": i["title"], "author": (i.get("user") or {}).get("login"),
                    "state": "merged" if (i.get("pull_request") or {}).get("merged_at") else i["state"], "draft": i.get("draft", False),
                    "updated_at": i["updated_at"], "created_at": i["created_at"], "conversation_comments": i.get("comments", 0),
                    "url": i["html_url"], "my_role": []})
                m["my_role"].append(rel)
        prs = sorted(merged.values(), key=lambda p: p["updated_at"], reverse=True)[:limit]
        return {"login": me, "relation": relation, "state": state, "count": len(prs), "pull_requests": prs}

    async def pr_feedback(self, repo: str, number: int, only_by: str | None = None, exclude_by: str | None = None,
                          max_items: int = 40) -> dict:
        """Reviews, inline review comments and conversation comments of one pull request, newest first. `only_by` / `exclude_by`
        take a login or "me"."""
        me = await self.me()
        only = me if (only_by or "").lower() == "me" else only_by
        excl = me if (exclude_by or "").lower() == "me" else exclude_by

        def keep(user: str | None) -> bool:
            u = (user or "").lower()
            return (not only or u == only.lower()) and not (excl and u == excl.lower())

        async def limited(coro):
            async with self._sem:
                return await coro

        pr, reviews, inline, convo, commits = await asyncio.gather(
            limited(self.get(f"/repos/{repo}/pulls/{number}")),
            limited(self.paged(f"/repos/{repo}/pulls/{number}/reviews", limit=100)),
            limited(self.paged(f"/repos/{repo}/pulls/{number}/comments", limit=200)),
            limited(self.paged(f"/repos/{repo}/issues/{number}/comments", limit=100)),
            limited(self.paged(f"/repos/{repo}/pulls/{number}/commits", limit=300)))
        action = action_needed(me, (pr.get("user") or {}).get("login"), reviews, inline, convo, commits)
        rev = [{"kind": "review", "by": (r.get("user") or {}).get("login"), "at": r.get("submitted_at"), "state": r["state"],
                "text": clip(r.get("body")), "url": r.get("html_url")}
               for r in reviews if keep((r.get("user") or {}).get("login")) and (r.get("body") or r["state"] in ("APPROVED", "CHANGES_REQUESTED"))]
        ins = [{"kind": "inline", "by": (c.get("user") or {}).get("login"), "at": c["created_at"], "file": c.get("path"),
                "line": c.get("line") or c.get("original_line"), "reply": bool(c.get("in_reply_to_id")), "text": clip(c.get("body")),
                "url": c["html_url"]} for c in inline if keep((c.get("user") or {}).get("login"))]
        con = [{"kind": "comment", "by": (c.get("user") or {}).get("login"), "at": c["created_at"], "text": clip(c.get("body")),
                "url": c["html_url"]} for c in convo if keep((c.get("user") or {}).get("login"))]
        items = sorted(rev + ins + con, key=lambda x: x["at"] or "", reverse=True)
        return {"repo": repo, "number": number, "title": pr["title"], "author": (pr.get("user") or {}).get("login"),
                "state": "merged" if pr.get("merged") else pr["state"], "url": pr["html_url"],
                "action": action, "counts": {"reviews": len(rev), "inline": len(ins), "comments": len(con)}, "truncated": len(items) > max_items,
                "feedback": items[:max_items]}

    async def review_feedback(self, scope: str = "on_my_prs", state: str = "open", max_prs: int = 10, days: int = 30) -> dict:
        """scope "on_my_prs": feedback from others on pull requests I opened. scope "by_me": my own review comments on pull
        requests somebody else opened. Pull requests without matching feedback in the last `days` days are left out."""
        if scope not in ("on_my_prs", "by_me"):
            raise GitHubError("scope must be on_my_prs or by_me")
        me = await self.me()
        if scope == "on_my_prs":
            prs = (await self.pull_requests("authored", state, max_prs))["pull_requests"]
            kw = {"exclude_by": me}
        else:
            found = await asyncio.gather(self.pull_requests("reviewed", state, max_prs), self.pull_requests("commented", state, max_prs))
            seen: dict[tuple, dict] = {}
            for res in found:
                for p in res["pull_requests"]:
                    if (p["author"] or "").lower() != me.lower():
                        seen[(p["repo"], p["number"])] = p
            prs = sorted(seen.values(), key=lambda p: p["updated_at"], reverse=True)[:max_prs]
            kw = {"only_by": me}
        cut = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        results = await asyncio.gather(*(self.pr_feedback(p["repo"], p["number"], max_items=15, **kw) for p in prs), return_exceptions=True)
        out, failed = [], 0
        for r in results:
            if isinstance(r, Exception):
                failed += 1
                continue
            r["feedback"] = [f for f in r["feedback"] if (f["at"] or "") >= cut]
            if r["feedback"] or (r.get("action") or {}).get("required"):  # a pull request that still needs me stays, however old the comment
                out.append(r)
        out.sort(key=lambda r: (r["feedback"][0]["at"] if r["feedback"] else (r["action"] or {}).get("since")) or "", reverse=True)
        return {"login": me, "scope": scope, "state": state, "days": days, "pull_requests_checked": len(prs),
                "pull_requests_with_feedback": len(out), "could_not_read": failed, "results": out,
                "note": "Open the conversation of a pull request to see which threads are resolved, and to reply or resolve them."}

    # ---- the conversation of one pull request, and the things you can do in it ---------------------------------------------------

    async def graphql(self, query: str, variables: dict) -> dict:
        r = await self.http.post(graphql_url(self.http.base_url), json={"query": query, "variables": variables})
        self._check(r)
        data = r.json()
        if data.get("errors"):
            msg = "; ".join(e.get("message", "") for e in data["errors"])[:300]
            if "Resource not accessible" in msg or "FORBIDDEN" in str(data["errors"]):
                raise GitHubError(f"GitHub refused: {msg}. The token needs write access to the repository (and SSO authorisation if the organisation uses it).")
            raise GitHubError(f"GitHub error: {msg}")
        return data["data"]

    async def conversation(self, repo: str, number: int) -> dict:
        """The pull request as GitHub's conversation tab shows it: description, comments, reviews and review threads with their replies, whether
        each thread is resolved, and what it needs from me. Chronological."""
        owner, _, name = repo.partition("/")
        if not owner or not name:
            raise GitHubError("repo must look like owner/name")
        d = await self.graphql(GQL_PR, {"owner": owner, "name": name, "number": int(number)})
        pr = (d.get("repository") or {}).get("pullRequest")
        if not pr:
            raise GitHubError(f"Not found: {repo}#{number}")
        me = d["viewer"]["login"]
        self._login = me
        who = lambda n: (n.get("author") or {}).get("login") or "ghost"  # noqa: E731  (deleted accounts have no author)
        timeline = []
        for c in (pr.get("comments") or {}).get("nodes", []):
            timeline.append({"kind": "comment", "id": c["id"], "by": who(c), "at": c["createdAt"], "text": text(c.get("body")), "url": c.get("url") or ""})
        for r in (pr.get("reviews") or {}).get("nodes", []):
            if r.get("body") or r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):  # a bare "commented" review only wraps its threads
                timeline.append({"kind": "review", "id": r["id"], "by": who(r), "at": r.get("createdAt") or "", "state": r["state"], "text": text(r.get("body")), "url": r.get("url") or ""})
        unresolved = 0
        for t in (pr.get("reviewThreads") or {}).get("nodes", []):
            comments = [{"id": c["id"], "by": who(c), "at": c["createdAt"], "text": text(c.get("body")), "url": c.get("url") or ""} for c in (t.get("comments") or {}).get("nodes", [])]
            if not comments:
                continue
            hunk = ((t["comments"]["nodes"][0].get("diffHunk")) or "").split("\n")[-8:]
            needs = (not t["isResolved"]) and comments[-1]["by"].lower() != me.lower()
            unresolved += 0 if t["isResolved"] else 1
            timeline.append({"kind": "thread", "id": t["id"], "path": t.get("path") or "", "line": t.get("line") or t.get("originalLine"), "outdated": bool(t.get("isOutdated")),
                             "resolved": bool(t["isResolved"]), "resolved_by": ((t.get("resolvedBy") or {}).get("login")) or "", "diff": "\n".join(hunk),
                             "comments": comments, "at": comments[0]["at"], "last_at": comments[-1]["at"], "needs_reply": needs})
        timeline.sort(key=lambda x: x["at"])
        reviewers = [(n.get("requestedReviewer") or {}) for n in (pr.get("reviewRequests") or {}).get("nodes", [])]
        return {"viewer": me, "pr": {
            "repo": repo, "number": pr["number"], "id": pr["id"], "title": pr["title"], "body": text(pr.get("body")), "url": pr["url"], "author": who(pr),
            "state": "merged" if pr.get("merged") else pr["state"].lower(), "draft": bool(pr.get("isDraft")), "base": pr.get("baseRefName") or "", "head": pr.get("headRefName") or "",
            "additions": pr.get("additions") or 0, "deletions": pr.get("deletions") or 0, "files": pr.get("changedFiles") or 0,
            "review_decision": (pr.get("reviewDecision") or "").lower(), "created_at": pr.get("createdAt") or "", "updated_at": pr.get("updatedAt") or "",
            "labels": [x["name"] for x in (pr.get("labels") or {}).get("nodes", [])], "requested_reviewers": [r.get("login") or r.get("name") for r in reviewers if r]},
            "counts": {"threads": sum(1 for x in timeline if x["kind"] == "thread"), "unresolved": unresolved, "needs_reply": sum(1 for x in timeline if x.get("needs_reply"))},
            "timeline": timeline}

    async def reply_to_thread(self, thread_id: str, body: str) -> dict:
        if not body.strip():
            raise GitHubError("the reply is empty")
        d = await self.graphql(GQL_REPLY, {"id": thread_id, "body": body})
        c = d["addPullRequestReviewThreadReply"]["comment"]
        return {"ok": True, "comment_id": c["id"], "url": c.get("url") or ""}

    async def set_thread_resolved(self, thread_id: str, resolved: bool) -> dict:
        d = await self.graphql(GQL_RESOLVE if resolved else GQL_UNRESOLVE, {"id": thread_id})
        t = d["resolveReviewThread" if resolved else "unresolveReviewThread"]["thread"]
        return {"ok": True, "thread_id": t["id"], "resolved": bool(t["isResolved"])}

    async def comment_on_pr(self, repo: str, number: int, body: str) -> dict:
        if not body.strip():
            raise GitHubError("the comment is empty")
        r = await self.http.post(f"/repos/{repo}/issues/{int(number)}/comments", json={"body": body})
        self._check(r)
        c = r.json()
        return {"ok": True, "comment_id": str(c.get("id")), "url": c.get("html_url") or ""}

    async def notifications(self, since: str = "", limit: int = 30) -> dict:
        """What GitHub itself says needs me (review requests, mentions, replies, assignments), newest first. One cheap call: the hub uses it to
        learn that something changed before it looks closer."""
        params = {"participating": "true", "all": "false", "per_page": min(max(limit, 1), 50)}
        if since:
            params["since"] = since
        r = await self.http.get("/notifications", params=params)
        self._check(r)
        out = []
        for n in r.json():
            sub = n.get("subject") or {}
            out.append({"id": n["id"], "reason": n.get("reason", ""), "repo": (n.get("repository") or {}).get("full_name", ""), "title": sub.get("title", ""),
                        "type": sub.get("type", ""), "updated_at": n.get("updated_at", ""), "url": html_url(sub.get("url", ""))})
        out.sort(key=lambda x: x["updated_at"], reverse=True)
        return {"count": len(out), "latest": out[0]["updated_at"] if out else "", "notifications": out}
