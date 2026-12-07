"""Focus View: pinned Atlassian work, current Attention items, and on-demand briefings."""
import json
from urllib.parse import quote, urlparse

import streamlit as st

from core import api_client as api
from views import attention

TOOLS = {"project": "getVisibleJiraProjects", "space": "getConfluenceSpaces"}
DISCOVERY = {
    "project": ("listJiraProjects", "list Jira projects", "maxResults"),
    "space": ("listConfluenceSpaces", "list Confluence spaces", "limit"),
}


def _items(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("values", "results", "projects", "spaces"):
            if isinstance(payload.get(key), list):
                return payload[key]
        if "data" in payload:
            return _items(payload["data"])
    raise ValueError("The Atlassian server returned an unrecognized list format.")


def _call(plugin, name, args, approved):
    try:
        res = api.post(f"/api/plugins/{plugin['id']}/tools/{name}/call", {"args": args, "confirm": approved})
    except api.ApiError as e:
        if e.status == 409 and isinstance(e.detail, dict) and e.detail.get("needs_confirmation"):
            raise ValueError(f"{name} requires confirmation. Approve the read calls below and load again.") from e
        raise
    if res["is_error"]:
        raise ValueError(f"Atlassian returned an error: {res['text'][:300]}")
    if name == "discover" and res["json"] is None:
        text = res["text"].lstrip()
        try:
            payload, end = json.JSONDecoder().raw_decode(text)
        except ValueError as e:
            raise ValueError("Atlassian discover returned an unrecognized response format.") from e
        trailing = text[end:].strip()
        if trailing and not trailing.lower().startswith("also matched"):
            raise ValueError("Atlassian discover returned unexpected text after its response.")
        return payload
    return res["json"]


def _list(plugin, kind, site, approved=False):
    tools = api.get(f"/api/plugins/{plugin['id']}/tools")
    name = TOOLS[kind]
    tool = next((t for t in tools if t["name"] == name), None)
    if tool:
        properties = tool.get("input_schema", {}).get("properties", {})
        args = {"cloudId": site}
        for key in ("maxResults", "limit"):
            if key in properties:
                args[key] = 100
                break
        rows = _items(_call(plugin, name, args, approved))
    else:
        available = {t["name"] for t in tools if t.get("enabled", True)}
        if not {"discover", "executeRead"}.issubset(available):
            raise ValueError(f"This MCP server does not offer {name} or the discover and executeRead tools.")
        operation, query, limit_key = DISCOVERY[kind]
        results = _items(_call(plugin, "discover", {"query": query}, approved))
        if not any(isinstance(item, dict) and item.get("name") == operation
                   and item.get("executeTool") == "executeRead" for item in results):
            raise ValueError(f"Atlassian did not advertise the read operation {operation}.")
        args = {"name": operation, "cloudId": site, "inputs": {limit_key: 100}}
        rows = _items(_call(plugin, "executeRead", args, approved))
    return [{"kind": kind, "key": str(row["key"]), "name": str(row.get("name") or row["key"]),
             "plugin_id": plugin["id"], "site": site}
            for row in rows if isinstance(row, dict) and row.get("key")]


def _pin_id(pin):
    return (pin["plugin_id"], pin["site"], pin["kind"], pin["key"])


def _link(pin):
    site = pin["site"].rstrip("/")
    parsed = urlparse(site)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        return ""
    key = quote(pin["key"], safe="")
    return f"{site}/jira/software/c/projects/{key}/boards" if pin["kind"] == "project" else f"{site}/wiki/spaces/{key}"


def projects():
    st.title("Projects & Spaces")
    st.caption("Pin Jira projects and Confluence spaces from a connected Atlassian MCP. Pins are saved to your account.")
    try:
        user = api.get("/api/auth/me")
        plugins = api.get("/api/plugins")
    except api.ApiError as e:
        st.error(f"Could not load Focus View: {e.detail}")
        return
    pins = user.get("preferences", {}).get("focus_pins", [])
    for index, pin in enumerate(pins):
        with st.container(border=True):
            st.write(f"{'Jira project' if pin['kind'] == 'project' else 'Confluence space'}: **{pin['name']}** ({pin['key']})")
            link = _link(pin)
            if link:
                st.link_button("Open in Atlassian", link)
            else:
                st.caption("Open in Atlassian requires the integration's site to be an HTTPS site URL rather than a cloud ID.")
            if st.button("Remove pin", key=f"focus-remove-{index}"):
                try:
                    updated = api.patch("/api/auth/me", {"preferences": {"focus_pins": pins[:index] + pins[index + 1:]}})
                    st.session_state["user"] = updated
                    st.rerun()
                except api.ApiError as e:
                    st.error(f"Could not remove pin: {e.detail}")
    if not pins:
        st.info("No pinned projects or spaces yet.")
    eligible = [p for p in plugins if p["enabled"] and p["status"] == "ready" and
                urlparse(p.get("config", {}).get("url", "")).hostname == "mcp.atlassian.com"]
    if not eligible:
        st.info("Connect an Atlassian hosted MCP under Admin → Integrations to select projects and spaces.")
        return
    plugin = st.selectbox("Atlassian integration", eligible, format_func=lambda p: p["name"])
    site = (plugin["config"].get("jira_cloud_id") or "").strip()
    if not site:
        st.warning("Set Jira site URL or cloud ID for Attention in this integration's settings first.")
        return
    approved = st.checkbox("Approve the read-only tool calls needed to load projects and spaces",
                           key=f"focus-read-approval-{plugin['id']}",
                           help="Tools requiring confirmation cannot run without approval. Uncheck to withdraw approval.")
    if st.button("Load projects and spaces"):
        found, errors = [], []
        for kind in TOOLS:
            try:
                found.extend(_list(plugin, kind, site, approved))
            except (api.ApiError, ValueError) as e:
                errors.append(f"{kind.title()}: {getattr(e, 'detail', str(e))}")
        st.session_state["focus_results"] = {"user_id": user["id"], "plugin_id": plugin["id"], "site": site, "items": found, "errors": errors}
    results = st.session_state.get("focus_results")
    if not results or results.get("user_id") != user["id"] or results["plugin_id"] != plugin["id"] or results["site"] != site:
        return
    for error in results["errors"]:
        st.warning(error)
    st.caption("Showing up to the first 100 results per type; access depends on your Atlassian permissions.")
    choices = results["items"]
    selected_ids = {_pin_id(pin) for pin in pins}
    labels = {i: f"{p['kind'].title()}: {p['name']} ({p['key']})" for i, p in enumerate(choices)}
    selected = st.multiselect("Select projects and spaces to pin", list(labels),
                              default=[i for i, p in enumerate(choices) if _pin_id(p) in selected_ids],
                              format_func=lambda i: labels[i])
    if st.button("Save pins"):
        loaded_ids = {_pin_id(pin) for pin in choices}
        retained = [pin for pin in pins if _pin_id(pin) not in loaded_ids]
        try:
            user = api.patch("/api/auth/me", {"preferences": {"focus_pins": retained + [choices[i] for i in selected]}})
            st.session_state["user"] = user
            st.success("Pins saved.")
            st.rerun()
        except api.ApiError as e:
            st.error(f"Could not save pins: {e.detail}")


def activity():
    st.title("My Activity Feed")
    st.info("Shows the existing Attention scan, including supported Jira and Webex activity. Jira mentions and Confluence comments are not yet collected; this is not a complete unread feed.")
    attention.render()


def briefing():
    st.title("Daily Briefing")
    st.caption("Generated only when requested. A configured language model and connected integrations are required.")
    try:
        user = api.get("/api/auth/me")
    except api.ApiError as e:
        st.error(f"Could not load your pinned projects: {e.detail}")
        return
    pins = user.get("preferences", {}).get("focus_pins", [])
    context = ", ".join(f"{p['kind']} {p['key']} ({p['name']})" for p in pins) or "no pinned projects or spaces"
    st.caption(f"Pinned: {context}")
    prompts = {
        "Status briefing": "Summarize my top three priority Jira issues, their current status, and blockers.",
        "Catch me up": "Summarize the five most recent comments or document changes in my pinned projects and spaces.",
        "Blocker alert": "Identify Jira issues that are flagged, blocked, or waiting on someone else.",
    }
    for label, prompt in prompts.items():
        if st.button(label, key=f"focus-{label}"):
            attention.ask_assistant(f"{prompt} My pinned areas: {context}. Use connected tools, identify sources and state any unavailable data; do not invent facts.")
