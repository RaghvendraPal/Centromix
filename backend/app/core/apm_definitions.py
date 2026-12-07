"""Load Centromix's bundled APM agent and skill definitions."""
import os
from pathlib import Path

import yaml

REQUIRED_SKILLS = {
    "jira-attention", "jira-close", "jira-transition", "jira-create-from-reference", "jira-update",
    "jira-comment", "jira-summarize", "jira-test-plan", "github-my-repos", "github-open-prs",
    "github-review-comments-on-my-prs", "github-my-review-comments", "webex-space-digest",
    "webex-unread", "webex-attention", "webex-reply", "attention-digest",
}


def _root() -> Path:
    override = os.environ.get("CENTROMIX_APM_DIR")
    return Path(override) if override else Path(__file__).resolve().parents[3] / ".apm"


def _read(path: Path) -> tuple[dict, str]:
    try:
        text = path.read_text(encoding="utf-8")
        parts = text.split("---", 2)
        if len(parts) != 3 or parts[0].strip():
            raise ValueError("expected YAML front matter")
        front = yaml.safe_load(parts[1])
        body = parts[2].strip()
        if not isinstance(front, dict) or not body:
            raise ValueError("expected front matter and nonempty instructions")
        if not isinstance(front.get("name"), str) or not isinstance(front.get("description"), str):
            raise ValueError("name and description must be strings")
        if not isinstance(front.get("metadata"), dict):
            raise ValueError("Centromix metadata is required")
        return front, body
    except (OSError, UnicodeError, yaml.YAMLError, ValueError) as exc:
        raise RuntimeError(f"Cannot load APM definition {path}: {exc}") from exc


def load_skills() -> list[dict]:
    directory = _root() / "skills"
    if not directory.is_dir():
        raise RuntimeError(f"APM skills directory is missing: {directory}")
    result = []
    for path in sorted(directory.glob("*/SKILL.md")):
        front, instructions = _read(path)
        name, meta = front["name"], front["metadata"]
        if name != path.parent.name:
            raise RuntimeError(f"APM skill name does not match directory: {path}")
        title, applies, order = meta.get("centromix-title"), meta.get("centromix-applies-to"), meta.get("centromix-order")
        if not all(isinstance(value, str) and value for value in (title, applies, order)) or not order.isdigit():
            raise RuntimeError(f"Invalid Centromix skill metadata: {path}")
        result.append((int(order), {"id": name, "title": title, "description": front["description"],
                                    "instructions": instructions, "applies_to": applies.split(",")}))
    missing = REQUIRED_SKILLS - {skill["id"] for _, skill in result}
    if missing:
        raise RuntimeError(f"Missing required APM skills in {directory}: {', '.join(sorted(missing))}")
    if len({order for order, _ in result}) != len(result):
        raise RuntimeError(f"Duplicate Centromix skill order in {directory}")
    return [skill for _, skill in sorted(result, key=lambda entry: entry[0])]


def load_agents() -> dict[str, dict]:
    result = {}
    for ident in ("generic", "jira", "webex", "attention", "github", "sonar"):
        path = _root() / "agents" / f"{ident}-agent.agent.md"
        front, instructions = _read(path)
        if front["name"] != f"{ident}-agent":
            raise RuntimeError(f"APM agent name does not match filename: {path}")
        label = front["metadata"].get("centromix-label")
        if not isinstance(label, str):
            raise RuntimeError(f"Invalid Centromix agent metadata: {path}")
        result[ident] = {"description": front["description"], "instructions": instructions}
        if label:
            result[ident]["label"] = label
    return result
