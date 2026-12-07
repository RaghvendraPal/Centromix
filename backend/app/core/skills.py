"""Skills: ready-made playbooks for a task ("close issues", "summarise unread Webex"). The router picks the ones a request
matches and only their instructions reach the model, so prompts stay short and every task follows the same steps.

Built-in skills are loaded from the bundled APM package. Admins can edit or disable them, or add their own, in the UI (stored in the `skills` table; a row
with a built-in's id overrides it, deleting the row resets it)."""
from datetime import datetime

from .db import SessionLocal
from .models import Skill


from .apm_definitions import load_skills


BUILTIN = load_skills()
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
