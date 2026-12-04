"""Mention detection (R4)."""


def mentions_me(msg: dict, me: dict, include_all: bool = True) -> bool:
    pid = me.get("id", "")
    if pid and pid in (msg.get("mentionedPeople") or []):
        return True
    if include_all and "all" in (msg.get("mentionedGroups") or []):
        return True
    text = f"{msg.get('text', '')} {msg.get('html', '')}"
    if pid and pid in text:  # <@personId:...> markup fallback
        return True
    name = me.get("displayName")
    return bool(name and f"@{name}".lower() in text.lower())


def filter_messages(messages: list[dict], me: dict, include_all: bool = True) -> list[dict]:
    return [m for m in messages if mentions_me(m, me, include_all)]
