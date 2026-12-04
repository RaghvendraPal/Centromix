"""Runtime settings managed from the UI (stored in Postgres, secrets encrypted).

Precedence: value saved in the UI  >  environment variable (optional seed)  >  default.
Bootstrap values needed before the DB is reachable (DATABASE_URL, REDIS_URL, APP_SECRET_KEY)
stay in the environment (see config.py).
"""
import json
import logging
from typing import Any

from .config import settings as env
from .db import SessionLocal
from .models import AppSetting
from . import secret_store

# key -> (label, type, secret, help)
SCHEMA: dict[str, dict[str, Any]] = {
    "anthropic_api_key": {"label": "Anthropic API key", "type": "str", "secret": True,
                          "help": "Used by chat and summaries."},
    "llm_model": {"label": "LLM model (legacy)", "type": "str", "secret": False, "help": "Superseded by the LLM tab."},
    "llm_provider": {"label": "LLM provider", "type": "str", "secret": False, "help": "Chosen in the LLM tab."},
    "llm_redaction": {"label": "Mask sensitive values before they reach the model", "type": "bool", "secret": False,
                      "help": "Stored secrets and credential-looking values (tokens, keys, passwords, private keys, JWTs, card numbers, SSNs) "
                              "are replaced by [REDACTED:...] in everything sent to any model, and in what comes back. Keep on."},
    "llm_redact_emails": {"label": "Also mask email addresses", "type": "bool", "secret": False,
                          "help": "The model sees [MAIL_1] instead of an address; the hub swaps the real address back into tool calls and into the answer you read."},
    "remi_enabled": {"label": "Remi voice assistant", "type": "bool", "secret": False,
                     "help": "A floating assistant on every page: it opens a panel with an animated face, asks the AI Assistant and shows (and, if a voice is "
                             "installed on the device, reads aloud) the answer. You can always type to it. Voice listening (\"Hey Remi\") works only when an "
                             "on-device speech model is installed: speech is never sent to Google, Microsoft or any other service."},
    "llm_mask_names": {"label": "Mask people's names", "type": "bool", "secret": False,
                       "help": "Names that integrations return (assignee, reporter, comment author, Webex sender, meeting participant, GitHub author) become "
                               "[PERSON_1], [PERSON_2] ... for the model, everywhere they appear, including in what you type. The hub swaps the real names back "
                               "into tool calls and the answer you read, so the assistant can still tell people apart. Names in plain sentences that no field "
                               "names are not recognised."},
    "llm_mask_network": {"label": "Mask URLs, hostnames, IP addresses and SSH details", "type": "bool", "secret": False,
                         "help": "The model sees [URL_1], [HOST_2], [IP_3], [SSH_4] instead. The hub swaps the real values back into the tool "
                                 "calls and the answer you read, so links and hosts still work. SSH keys, key paths and fingerprints are masked for good."},
    "llm_custom_terms": {"label": "Words to always mask before the model (separate with ;)", "type": "str", "secret": False,
                         "help": "Project code names, customer names, internal systems: anything the built-in patterns cannot know. "
                                 "Case-insensitive, at least 3 characters each. Example: Project Falcon; Acme Corp; payroll-db."},
    "agent_routing": {"label": "Route chat by intent to specialist agents", "type": "bool", "secret": False,
                      "help": "Each message is matched to the integrations (agents) it needs, so the model sees fewer tools and "
                              "follows that integration's playbook. Costs one short extra model call per message."},
    "attention_enabled": {"label": "Attention agent: scan in the background", "type": "bool", "secret": False,
                          "help": "Regularly looks through the connected integrations (Jira, Webex) for things that need your attention."},
    "attention_interval_minutes": {"label": "Attention scan interval for Webex messaging (minutes)", "type": "int", "secret": False,
                                   "help": "How often the slower sources are scanned (Webex asks for gentle use). At least 5."},
    "attention_fast_interval_minutes": {"label": "Attention scan interval for Jira, GitHub and meetings (minutes)", "type": "int", "secret": False,
                                        "help": "How often the cheap sources are checked: this is roughly how late a notification can be. At least 1. Only a "
                                                "small check runs most times; the full look happens when something changed."},
    "notifications_enabled": {"label": "Notify about new items that need my attention", "type": "bool", "secret": False,
                              "help": "The desktop app shows a native notification and a badge; the browser shows a toast and a bell. Turn off for none."},
    "notify_min_priority": {"label": "Lowest priority that notifies (0-100)", "type": "int", "secret": False,
                            "help": "Mentions, replies, review requests and due dates are 60 and above; 'watching' items are 30. Default 50."},
    "attention_ai": {"label": "Attention agent: write a one-line reason with the model", "type": "bool", "secret": False,
                     "help": "One batched model call per scan for new items only. Off = plain rule-based reasons."},
    "attention_quiet_hours": {"label": "Attention quiet hours (UTC, HH:MM-HH:MM)", "type": "str", "secret": False,
                              "help": "No scans in this period, for example 22:00-07:00. Empty = always scan."},
    "public_api_url": {"label": "Public API URL", "type": "str", "secret": False,
                       "help": "Base URL browsers use to reach the API; the OAuth redirect URI is <this>/api/oauth/callback."},
    "frontend_url": {"label": "Public UI URL", "type": "str", "secret": False,
                     "help": "Where users return after OAuth sign-in."},
    "allow_stdio_from_ui": {"label": "Allow stdio MCPs from the UI", "type": "bool", "secret": False,
                            "help": "stdio MCPs run commands inside the API container. Keep off unless needed."},
    "allow_registration": {"label": "Allow self-registration", "type": "bool", "secret": False,
                           "help": "The first user always can register (and becomes admin). Afterwards only when on."},
    "access_token_minutes": {"label": "Access token lifetime (minutes)", "type": "int", "secret": False, "help": ""},
    "session_minutes": {"label": "Session length (minutes)", "type": "int", "secret": False,
                        "help": "How long a sign-in lasts before the user must continue or sign in again."},
    "session_warning_seconds": {"label": "Session expiry warning (seconds)", "type": "int", "secret": False,
                                "help": "The UI asks the user to continue or sign out this long before the session ends."},
    "cache_ttl": {"label": "Cache TTL (seconds)", "type": "int", "secret": False,
                  "help": "How long Webex spaces/messages are cached in Redis."},
    "mcp_connect_timeout": {"label": "MCP connect timeout (s)", "type": "float", "secret": False, "help": ""},
    "mcp_call_timeout": {"label": "MCP tool call timeout (s)", "type": "float", "secret": False, "help": ""},
}
_CASTS = {"str": str, "int": int, "float": float, "bool": lambda v: v if isinstance(v, bool) else str(v).lower() == "true"}
LEGACY_KEY = "omni_enabled"  # what remi_enabled used to be called
_db_values: dict[str, Any] = {}


def meta_for(key: str) -> dict[str, Any] | None:
    """Static settings, plus the per-provider LLM settings `llm.<provider>.<field>` declared by the provider adapters."""
    if key in SCHEMA:
        return SCHEMA[key]
    parts = key.split(".")
    if len(parts) == 3 and parts[0] == "llm":
        from ..llm_providers import COMMON_FIELDS, all_specs
        spec = all_specs().get(parts[1])
        f = next((f for f in (spec.fields if spec else ()) + COMMON_FIELDS if f.name == parts[2]), None)
        if f:
            return {"label": f.label, "type": "bool" if f.kind == "bool" else "str", "secret": f.kind == "secret", "help": f.help}
    return None


def load() -> None:
    """(Re)load overrides from the DB. Called at startup and after every save."""
    with SessionLocal() as db:
        rows = db.query(AppSetting).all()
    out: dict[str, Any] = {}
    for r in rows:
        if r.key == LEGACY_KEY and not r.is_secret:  # the voice assistant's switch was renamed: an administrator's earlier choice still counts
            out.setdefault("remi_enabled", json.loads(r.value))
            continue
        if meta_for(r.key) is None:
            continue
        if r.is_secret:
            try:
                raw = secret_store.get(secret_store.SETTING_REF.format(r.key)).get("v")
            except Exception as e:  # noqa: BLE001  (store unreachable: the setting is simply unset for now)
                logging.getLogger(__name__).error("cannot read secret setting %s: %s", r.key, e)
                continue
            if raw is None:
                continue
        else:
            raw = json.loads(r.value)
        out[r.key] = raw
    _db_values.clear()
    _db_values.update(out)


def get(key: str) -> Any:
    if key in _db_values:
        return _db_values[key]
    return getattr(env, key, None) if key in SCHEMA else None


def describe() -> list[dict]:
    """For the UI. Secret values are never returned, only whether one is set."""
    items = []
    for key, meta in SCHEMA.items():
        has_db = key in _db_values
        value = None if meta["secret"] else get(key)
        items.append({"key": key, **meta, "value": value,
                      "has_value": bool(get(key)) if meta["secret"] else True,
                      "source": "ui" if has_db else ("env/default")})
    return items


def update(values: dict[str, Any]) -> None:
    updates = []
    for key, val in values.items():
        meta = meta_for(key)
        if not meta:
            raise KeyError(f"unknown setting '{key}'")
        if val is None or (meta["secret"] and val == ""):
            continue  # blank secret = keep the existing one
        updates.append((key, _CASTS[meta["type"]](val), meta["secret"]))

    for key, val, is_secret in updates:
        if is_secret:
            secret_store.put(secret_store.SETTING_REF.format(key), {"v": val})

    with SessionLocal() as db:
        for key, val, is_secret in updates:
            row = db.get(AppSetting, key) or AppSetting(key=key)
            row.is_secret = is_secret
            if is_secret:
                row.value = ""  # the value lives in the credential store, not in this row
            else:
                row.value = json.dumps(val)
            db.add(row)
        db.commit()
    load()


def clear(key: str) -> None:
    """Remove a UI override (falls back to env/default)."""
    with SessionLocal() as db:
        row = db.get(AppSetting, key)
        if row:
            if row.is_secret:
                secret_store.delete(secret_store.SETTING_REF.format(key))
            db.delete(row)
            db.commit()
    load()


class _Runtime:
    """Attribute access to live values: rt.llm_model, rt.cache_ttl, ..."""

    def __getattr__(self, key: str) -> Any:
        if key not in SCHEMA:
            raise AttributeError(key)
        return get(key)


rt = _Runtime()
