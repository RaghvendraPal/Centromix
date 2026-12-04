"""Which tools may run without asking, and how to describe a change in plain words.

Reading and searching never needs approval; anything that changes data does. The server's own hint (`readOnlyHint`) is trusted
when it gives one. Without a hint the tool's name decides: a name with a write verb (create, update, delete, send, ...) is a
write, a name that is only reading (get, search, list, find, ...) is read-only, and anything unclear is treated as a write."""
import re

READ = {"get", "search", "list", "find", "read", "fetch", "lookup", "query", "describe", "show", "view", "count", "check", "download",
        "analyze", "analyse", "inspect", "browse", "retrieve", "resolve", "preview", "summarize", "summarise", "explain", "validate", "diff",
        "history", "info", "whoami", "me", "status", "log", "branch"}
WRITE = {"create", "update", "delete", "remove", "add", "edit", "set", "send", "post", "write", "transition", "assign", "move", "link",
         "unlink", "upload", "share", "close", "reopen", "merge", "comment", "reply", "submit", "invite", "cancel", "approve", "archive",
         "restore", "revoke", "grant", "push", "run", "execute", "trigger", "start", "stop", "change", "modify", "rename", "copy", "publish",
         "import", "attach", "save", "apply", "commit", "checkout", "reset", "resolve_issue", "watch", "unwatch", "vote", "label", "tag", "clone", "batch", "bulk"}
DESTRUCTIVE = {"delete", "remove", "revoke", "archive", "cancel", "unlink", "drop", "purge", "destroy"}
VERB = {"create": "Create", "update": "Update", "delete": "Delete", "remove": "Remove", "add": "Add", "edit": "Edit", "set": "Set",
        "send": "Send", "post": "Post", "write": "Write", "transition": "Move", "assign": "Assign", "move": "Move", "link": "Link",
        "unlink": "Unlink", "upload": "Upload", "share": "Share", "close": "Close", "reopen": "Reopen", "merge": "Merge",
        "comment": "Comment on", "reply": "Reply to", "submit": "Submit", "invite": "Invite", "cancel": "Cancel", "approve": "Approve",
        "archive": "Archive", "restore": "Restore", "revoke": "Revoke", "grant": "Grant", "push": "Push", "run": "Run", "execute": "Run",
        "trigger": "Trigger", "change": "Change", "modify": "Change", "rename": "Rename", "copy": "Copy", "publish": "Publish",
        "attach": "Attach", "commit": "Commit", "checkout": "Check out", "reset": "Reset", "clone": "Clone", "batch": "Batch", "bulk": "Bulk"}


def words(name: str) -> list[str]:
    """`jira_add_comment`, `webex-create-message`, `searchJiraIssuesUsingJql` -> lower-case words."""
    return re.findall(r"[a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name).lower())


def is_read_only(name: str, hint: bool | None, destructive_hint: bool | None = None) -> bool:
    if destructive_hint:
        return False
    if hint is not None:  # the server said so explicitly
        return bool(hint)
    w = words(name)
    if any(x in WRITE for x in w):
        return False
    return any(x in READ for x in w)


def is_destructive(name: str, hint: bool | None) -> bool:
    return bool(hint) or any(x in DESTRUCTIVE for x in words(name))


def describe(tool: str, plugin: str = "") -> str:
    """`jira_transition_issue` -> `Move issue`; `webex-create-thread-reply` -> `Create thread reply`."""
    w = [x for x in words(tool) if x not in {plugin.lower(), "jira", "webex", "confluence", "hub"}] or words(tool)
    verb = next((x for x in w if x in VERB), None)
    if not verb:
        return " ".join(w).capitalize()
    rest = [x for x in w if x != verb]
    return f"{VERB[verb]} {' '.join(rest)}".strip()
