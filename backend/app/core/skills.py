"""Skills: ready-made playbooks for a task ("close issues", "summarise unread Webex"). The router picks the ones a request
matches and only their instructions reach the model, so prompts stay short and every task follows the same steps.

Built-in skills live here. Admins can edit or disable them, or add their own, in the UI (stored in the `skills` table; a row
with a built-in's id overrides it, deleting the row resets it)."""
from datetime import datetime

from .db import SessionLocal
from .models import Skill


def _s(id, title, description, instructions, applies_to):
    return {"id": id, "title": title, "description": description, "instructions": instructions, "applies_to": applies_to}


BUILTIN = [
    _s("jira-attention", "Jira: what needs my attention", "List Jira issues that need my attention, are assigned to me, overdue, blocked or waiting for me.",
       """Run these searches and merge the results into one list with the most recently updated issues first, one line of reason each, plus each issue's current status and due date (mark the urgent ones): assigned to me and not
done; overdue or due within 3 days; highest priority; blocked or flagged; issues I own or watch where someone else commented after
my last comment. JQL examples: `assignee = currentUser() AND statusCategory != Done ORDER BY updated DESC`,
`duedate <= 3d AND assignee = currentUser() AND statusCategory != Done`, `watcher = currentUser() AND updated >= -3d AND
statusCategory != Done`, `flagged is not EMPTY AND assignee = currentUser()`. Request the status and duedate fields in every search. Read comments only for the few top candidates.
Finish by offering the next step (summarise, comment, move, close) for the top items.""", ["jira", "atlassian"]),
    _s("jira-close", "Jira: close issues", "Close, resolve or finish one or several Jira issues.",
       """For each issue get its available transitions first (they differ per project and issue type) and choose the one that means
done, closed or resolved (ask if several fit). List every issue with the transition you will use, and wait for approval. After
approval run them one by one and report each result; a failure of one must not stop the rest. Required transition fields (such as
resolution) come from the user or the issue: ask when unknown.""", ["jira", "atlassian"]),
    _s("jira-transition", "Jira: move to another state", "Move a Jira issue from one status to another (for example To Do to In Progress).",
       """Get the issue's transitions, pick the one matching the requested status by name, show the move (current status -> new
status) and transition after approval. If no transition leads there, say which statuses are reachable instead.""", ["jira", "atlassian"]),
    _s("jira-create-from-reference", "Jira: create from a reference issue", "Create a new Jira issue based on another issue (clone, follow-up, sub-task, test task).",
       """Read the reference issue (summary, description, type, priority, labels, components, parent or epic). Draft the new issue
reusing what applies, show the full draft, and after approval create it and link it to the reference (for example "relates to").
Ask for the project key when it is not obvious.""", ["jira", "atlassian"]),
    _s("jira-update", "Jira: update content", "Change the summary, description, priority, labels, assignee or other fields of a Jira issue.",
       """Show the old and the new text for every field you change, change only what was asked, and update after approval.""", ["jira", "atlassian"]),
    _s("jira-comment", "Jira: comment", "Add or reply with a comment on a Jira issue.",
       """Draft the comment, show it exactly as it will be posted (mentions and formatting included), and post after approval.""", ["jira", "atlassian"]),
    _s("jira-summarize", "Jira: summarise intent", "Summarise what a Jira issue is about: its goal, scope, status and open questions.",
       """Read the issue with its comments and links. Answer with Goal, Scope, Open questions, Current status and Next step, a few
lines each. Do not invent details that are not in the issue; say when something is missing.""", ["jira", "atlassian"]),
    _s("jira-test-plan", "Jira: test plan", "Create a test plan or test cases from the details of a Jira issue.",
       """From the description, acceptance criteria and comments produce: objective, scope and out of scope, assumptions, test
scenarios (ID, title, preconditions, steps, expected result), negative and edge cases, test data, risks and open questions. Keep it
in the chat unless the user asks to post it (as a comment, only after approval).""", ["jira", "atlassian"]),
    _s("github-my-repos", "GitHub: repositories I am part of", "List all GitHub repositories I own, collaborate on or reach through an organisation.",
       """Call github_my_repositories. Present a table: repository, my role (admin, write, read), private or public, last push. Group by
owner or organisation, most recently pushed first, and say how many there are and whether the list was cut short. Archived
repositories are left out unless the user asks. Offer to open one: its open pull requests or issues.""", ["github"]),
    _s("github-open-prs", "GitHub: my open pull requests", "List open pull requests I opened or contributed to (reviewed or commented on).",
       """Call github_my_pull_requests with relation "contributed" and state "open" (use "authored" when the user only wants the ones they
opened). Present newest activity first as a table: repository and number, title, author, my role (author, reviewer, commenter),
draft or not, last update, link. Put the ones I opened first when both kinds are shown. Offer to read the review comments of any of them.""", ["github"]),
    _s("github-review-comments-on-my-prs", "GitHub: review comments on my pull requests", "Check the review comments others left on the pull requests I opened.",
       """Call github_review_feedback with scope "on_my_prs" (state open unless asked otherwise). For each pull request show the title,
link and the newest feedback first: who, when, the file and line for inline comments, and what they ask for. Separate "changes
requested" and questions from approvals and remarks, and say which still look like action for me. Do not claim a comment is resolved: that
is not visible here. Offer to draft a reply; posting needs approval.""", ["github"]),
    _s("github-my-review-comments", "GitHub: my review comments on others' pull requests", "Check the review comments I wrote on pull requests that someone else opened.",
       """Call github_review_feedback with scope "by_me". For each pull request (opened by someone else) show the title, author, link and my
comments, newest first, with file and line. Where the pull request has newer activity after my last comment (read it with
github_pull_request_feedback without only_by), say so, so the user knows where a reply or a re-review is waiting.""", ["github"]),
    _s("webex-space-digest", "Webex: summarise a space for a period", "Summarise a named Webex space for the last hours or days (for example last 2 or 3 days).",
       """Call hub_webex_find_space first (ask the user to choose when several match), then hub_webex_read_space with `since_days` or
`since_hours`. Summarise by thread: who said what, decisions, open questions, actions with owners. Say how many messages you read
and if the read was cut short.""", ["webex"]),
    _s("webex-unread", "Webex: unread conversations", "Summarise unread Webex conversations, or list unread messages by sender.",
       """Call hub_webex_unread (it uses what has not been read or summarised in this hub yet). Summarise per space, newest first; for
"by sender" use its by_sender view. After summarising, call hub_webex_mark_read for the spaces you covered.""", ["webex"]),
    _s("webex-attention", "Webex: messages needing my attention", "Find recent Webex messages that need my attention or a reply.",
       """Call hub_webex_attention. Present direct mentions first, then direct messages waiting for a reply, then replies in threads
the user took part in; within each group the newest first. Say why each needs attention and offer to draft a reply.""", ["webex"]),
    _s("webex-reply", "Webex: reply to someone", "Reply to a Webex message, thread or person.",
       """Find the thread or the direct space, draft the reply and show it exactly as it will be sent. Send only after approval: use a
thread reply when answering inside a thread, and the person's email for a direct message.""", ["webex"]),
    _s("attention-digest", "What needs my attention across tools", "What needs my attention today across all my tools: Jira, Webex and others.",
       """Read the saved attention list (list_attention); scan again first if it is stale or the user asks. Present one list,
newest activity first, grouped by source, with a one-line reason and a suggested next action each. Keep it short; offer to open,
summarise or reply to any item, which needs the Jira, Webex or GitHub agent.""", ["attention"]),
]
_BY_ID = {k["id"]: k for k in BUILTIN}


def all_skills() -> list[dict]:
    """Built-ins merged with the database: overrides replace a built-in, other rows are custom skills."""
    with SessionLocal() as db:
        rows = {r.id: r for r in db.query(Skill).all()}
    out = []
    for k in BUILTIN:
        r = rows.pop(k["id"], None)
        item = {**k, "builtin": True, "enabled": True, "overridden": False}
        if r:
            item.update(title=r.title, description=r.description, instructions=r.instructions, applies_to=list(r.applies_to or []),
                        enabled=r.enabled, overridden=True)
        out.append(item)
    for r in rows.values():
        out.append({"id": r.id, "title": r.title, "description": r.description, "instructions": r.instructions,
                    "applies_to": list(r.applies_to or []), "builtin": False, "enabled": r.enabled, "overridden": False})
    return out


def available(specs: list[dict]) -> list[dict]:
    """Enabled skills that can run now, each with `agent_ids`: the connected agents it needs ([] for cross-tool skills)."""
    out = []
    for k in all_skills():
        if not k["enabled"]:
            continue
        words = [w.lower() for w in k["applies_to"]]
        if "*" in words or not words:
            out.append({**k, "agent_ids": []})
            continue
        ids = [s["id"] for s in specs if any(w in f"{s['id']} {s['label']}".lower() for w in words)]
        if ids:
            out.append({**k, "agent_ids": ids})
    return out


def upsert(skill_id: str, data: dict) -> None:
    with SessionLocal() as db:
        row = db.get(Skill, skill_id) or Skill(id=skill_id)
        row.title, row.description, row.instructions = data["title"], data.get("description", ""), data.get("instructions", "")
        row.applies_to, row.enabled, row.updated_at = list(data.get("applies_to") or []), bool(data.get("enabled", True)), datetime.utcnow()
        db.add(row)
        db.commit()


def delete(skill_id: str) -> None:
    """Delete a custom skill, or reset a built-in one to its original text."""
    with SessionLocal() as db:
        row = db.get(Skill, skill_id)
        if row:
            db.delete(row)
            db.commit()


def is_builtin(skill_id: str) -> bool:
    return skill_id in _BY_ID
