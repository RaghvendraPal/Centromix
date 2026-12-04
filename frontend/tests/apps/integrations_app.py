"""Test harness page: the real Integrations page with the backend replaced by a small in-memory fake."""
import sys

sys.path.insert(0, "/app")
import streamlit as st

from core import api_client as api
from views import settings

ROVO = {"transport": "streamable_http", "url": "https://mcp.atlassian.com/v2/mcp",
        "headers": {"Authorization": "Bearer ${ACCESS_TOKEN}"},
        "auth": {"type": "oauth2", "authorize_url": "https://auth.atlassian.com/authorize",
                 "token_url": "https://auth.atlassian.com/oauth/token", "client_id": "",
                 "registration_url": "https://auth.atlassian.com/x/dcr/register", "scopes": ["read:me"]}}
WEBEX = {"transport": "streamable_http", "url": "https://mcp.webexapis.com/mcp/webex-messaging",
         "auth": {"type": "oauth2", "authorize_url": "https://webexapis.com/v1/authorize",
                  "token_url": "https://webexapis.com/v1/access_token", "client_id": "", "scopes": ["spark:mcp"]}}
CATALOG = [{"id": "atlassian", "name": "Jira & Confluence", "icon": "J", "description": "d", "config": ROVO, "secrets": []},
           {"id": "webex", "name": "Webex", "icon": "W", "description": "d", "config": WEBEX, "secrets": ["CLIENT_SECRET"]}]
PLUGINS = [{"id": "atlassian", "name": "Jira & Confluence", "icon": "J", "status": "needs_auth", "enabled": True, "error": None,
            "tool_count": 0, "secret_names": [], "config": ROVO}]
posted = st.session_state.setdefault("posted", [])


F = lambda name, label, kind="text", required=False, default="", help="", placeholder="": {  # noqa: E731
    "name": name, "label": label, "kind": kind, "required": required, "default": default, "help": help, "placeholder": placeholder}
COMMON = [F("ca_cert", "Extra CA certificate (PEM, optional)", "textarea"), F("verify_tls", "Verify TLS certificates", "bool", default="true"),
          F("headers", "Extra headers (JSON, optional)", "textarea")]
LLM = {"active": "anthropic", "providers": [
    {"id": "anthropic", "label": "Anthropic (Claude)", "description": "Claude", "common_fields": COMMON, "secrets_set": ["api_key"],
     "values": {"model": "claude-sonnet-5-5", "base_url": "", "verify_tls": "True"},
     "fields": [F("api_key", "API key", "secret", True), F("model", "Model", required=True, default="claude-sonnet-5-5"), F("base_url", "Base URL (optional)")]},
    {"id": "custom", "label": "Custom (OpenAI-compatible)", "description": "Any server", "common_fields": COMMON, "secrets_set": [],
     "values": {"base_url": "", "model": "", "verify_tls": "True"},
     "fields": [F("base_url", "Base URL", required=True), F("model", "Model", required=True), F("api_key", "API key (if the server needs one)", "secret")]}]}


SKILLS = [
    {"id": "jira-close", "title": "Jira: close issues", "description": "Close issues", "instructions": "Get transitions first.",
     "applies_to": ["jira"], "builtin": True, "enabled": True, "overridden": False},
    {"id": "jira-comment", "title": "Jira: comment", "description": "Comment on an issue", "instructions": "Draft first.",
     "applies_to": ["jira"], "builtin": True, "enabled": False, "overridden": True},
    {"id": "weekly", "title": "Weekly status", "description": "Write my weekly status", "instructions": "Five bullets please.",
     "applies_to": ["*"], "builtin": False, "enabled": True, "overridden": False},
]


def fake_get(path, **p):
    return {"/api/skills": SKILLS, "/api/plugins": PLUGINS, "/api/catalog": CATALOG, "/api/settings": [], "/api/credential-store": None, "/api/llm": LLM}[path]


api.get = fake_get
api.post = lambda path, body=None, **k: posted.append((path, body)) or {"status": "needs_auth", "tools": [], "error": "x", "reply": "ok"}
api.delete = lambda path: posted.append(("DELETE", path)) or []
api.put = lambda path, body=None, **k: posted.append((path, body)) or {}
settings._credstore = lambda: None
settings._general = lambda: None
settings.render()
