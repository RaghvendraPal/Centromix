"""Settings -> Integrations: add / test / edit / enable / remove any MCP from the UI."""
import json
import re
from urllib.parse import urlparse

import streamlit as st

from core import api_client as api
from core import notify, oauth_popup

BADGE = {"ready": ":green[●]", "connecting": ":orange[●]", "error": ":red[●]", "needs_auth": ":orange[●]",
         "needs_config": ":gray[●]", "disabled": ":gray[●]", "disconnected": ":gray[●]"}


def _parse_json(label: str, text: str):
    try:
        return json.loads(text or "{}")
    except ValueError:
        st.error(f"{label} is not valid JSON")
        return None


def _secrets(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _guided(cfg: dict, key: str) -> tuple[dict, dict]:
    """Friendly fields for the common settings. Returns (config overlay, secrets)."""
    over, secrets = {}, {}
    t = cfg.get("transport", "streamable_http")
    opts = ["streamable_http", "sse", "stdio"]
    over["transport"] = st.selectbox("Transport", opts, index=opts.index(t) if t in opts else 0, key=f"tr-{key}")
    if over["transport"] == "stdio":
        over["command"] = st.text_input("Command", cfg.get("command", ""), key=f"cmd-{key}")
        over["args"] = st.text_input("Arguments (space separated)", " ".join(cfg.get("args", [])), key=f"arg-{key}").split()
    else:
        over["url"] = st.text_input("MCP server URL", cfg.get("url", ""), key=f"url-{key}")
    auth = cfg.get("auth")
    if auth and auth.get("type") == "oauth2":
        scope_help = ("Every scope listed must be enabled on your OAuth app at the provider, "
                      "otherwise sign-in fails with invalid_scope.")
        if auth.get("registration_url"):
            st.caption("No Client ID or secret needed: the app registers itself with the provider the first time you "
                       "click OAuth sign-in. Save, then use the OAuth sign-in button on the Installed tab.")
            scopes = st.text_input("Scopes (space separated)", " ".join(auth.get("scopes", [])), key=f"scp-{key}", help=scope_help)
            over["auth"] = {**auth, "scopes": scopes.split()}
        else:
            st.markdown("**OAuth app** (Webex: developer.webex.com -> Integration)")
            st.caption(f"Redirect URI to register: `{_redirect_uri()}`")
            c1, c2 = st.columns(2)
            cid = c1.text_input("Client ID", auth.get("client_id", ""), key=f"cid-{key}")
            csec = c2.text_input("Client secret (blank = keep)", type="password", key=f"csec-{key}")
            scopes = st.text_input("Scopes (space separated)", " ".join(auth.get("scopes", [])), key=f"scp-{key}", help=scope_help)
            over["auth"] = {**auth, "client_id": cid, "scopes": scopes.split()}
            if csec:
                secrets["CLIENT_SECRET"] = csec
    return over, secrets


def _redirect_uri() -> str:
    try:
        vals = {s["key"]: s["value"] for s in api.get("/api/settings") if not s["secret"]}
        return f"{vals['public_api_url'].rstrip('/')}/api/oauth/callback"
    except Exception:  # noqa: BLE001
        return "<public API URL>/api/oauth/callback"


MODEL_DATA = {"Strict: mask secrets, URLs, hosts, IPs, usernames, emails and phone numbers (default)": "strict",
              "Mask secrets, URLs, hosts, IPs and usernames only": "mask", "Send nothing to the model": "withhold"}


def _installed(plugins):
    if not plugins:
        st.info("No MCPs yet. Add one in the next tab.")
    for p in plugins:
        with st.expander(f"{BADGE.get(p['status'], '')} {p['icon']} {p['name']} · {p['status']}"):
            if p.get("error"):
                st.error(p["error"])
            c = st.columns(5)
            if c[0].toggle("Enabled", p["enabled"], key=f"en-{p['id']}") != p["enabled"]:
                api.post(f"/api/plugins/{p['id']}/{'disable' if p['enabled'] else 'enable'}")
                st.rerun()
            if c[1].button("Reconnect", key=f"rc-{p['id']}"):
                api.post(f"/api/plugins/{p['id']}/reconnect")
                st.rerun()
            if (p["config"].get("auth") or {}).get("type") == "oauth2":
                with c[2]:  # one click opens the provider's sign-in in a new window, fresh every time
                    oauth_popup.render(p["id"])
            if c[4].button("Remove", key=f"rm-{p['id']}"):
                api.delete(f"/api/plugins/{p['id']}")
                st.rerun()

            st.caption(f"{p['tool_count']} tools · secrets stored: {', '.join(p['secret_names']) or 'none'}")
            n1, n2 = st.columns([4, 1])
            new_name = n1.text_input("Name (shown in the menu and to the assistant)", p["name"], key=f"nm-{p['id']}")
            new_icon = n2.text_input("Icon", p["icon"], key=f"ic-{p['id']}")
            over, g_secrets = _guided(p["config"], p["id"])
            if urlparse(p["config"].get("url", "")).hostname == "mcp.atlassian.com":
                over["jira_cloud_id"] = st.text_input(
                    "Jira site URL or cloud ID for Attention and chat", p["config"].get("jira_cloud_id", ""),
                    key=f"jira-cloud-{p['id']}",
                    help="For example https://your-site.atlassian.net. Attention scans use this site. Chat supplies it locally "
                         "when an Atlassian tool needs cloudId and the assistant omits it; an explicit cloudId takes precedence.")
            now = p["config"].get("model_data", "strict")
            label = st.selectbox("What the language model may see of this integration's content", list(MODEL_DATA), index=list(MODEL_DATA.values()).index(now) if now in MODEL_DATA.values() else 0,
                                 key=f"md-{p['id']}", help="Secrets, SSH keys and credential-looking values are always masked. Strict (default) also masks emails and phone numbers. "
                                                          "URLs, hosts, IPs, usernames and emails are shown to the model as placeholders and swapped back locally. "
                                                          "'Send nothing' keeps this integration's content from the model; its pages still work.")
            over["model_data"] = MODEL_DATA[label]
            with st.expander("Advanced: headers, env, raw JSON, extra secrets"):
                cfg = st.text_area("Config (JSON)", json.dumps(p["config"], indent=2), key=f"cfg-{p['id']}", height=200)
                sec = st.text_area("Set/replace secrets (NAME=value per line; blank = keep)", key=f"sec-{p['id']}")
            if st.button("Save changes", key=f"sv-{p['id']}"):
                parsed = _parse_json("Config", cfg)
                if parsed is not None:
                    try:
                        api.put(f"/api/plugins/{p['id']}", {"name": new_name.strip() or p["name"], "icon": new_icon.strip() or p["icon"],
                                                            "config": {**parsed, **over}, "secrets": {**_secrets(sec), **g_secrets}})
                        notify.success("Settings saved", rerun=True)
                    except api.ApiError as e:
                        st.error(e.detail)

            if p["status"] == "ready":
                st.markdown("**Tools** (disable or require confirmation)")
                tools = api.get(f"/api/plugins/{p['id']}/tools")
                ov, changed = {}, False
                for t in tools:
                    a, b = st.columns([3, 1])
                    en = a.checkbox(t["name"], t.get("enabled", True), key=f"te-{p['id']}-{t['name']}",
                                    help=t["description"][:200])
                    cf = b.checkbox("confirm", t.get("confirm", not t["read_only"]), key=f"tc-{p['id']}-{t['name']}")
                    ov[t["name"]] = {"enabled": en, "confirm": cf}
                if st.button("Save tool settings", key=f"ts-{p['id']}"):
                    api.put(f"/api/plugins/{p['id']}/tools", ov)
                    notify.success("Tool settings saved")


def _new_id(template_id: str | None, name: str, taken: set[str]) -> str | None:
    """The template's own id the first time; for another copy, the template id plus the name (so words the assistant and the
    Attention scan match on, such as "github", stay in the id even after a rename)."""
    if not template_id or template_id not in taken:
        return template_id
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"{template_id}-{slug}" if slug else None


def _add():
    catalog = api.get("/api/catalog")
    choice = st.selectbox("Template", ["Custom MCP"] + [c["name"] for c in catalog])
    tpl = next((c for c in catalog if c["name"] == choice), None)
    seed_cfg = tpl["config"] if tpl else {"transport": "streamable_http", "url": "", "headers": {}}
    if tpl:
        st.caption(tpl.get("description", ""))
    key = choice.replace(" ", "_")
    taken = {p["id"] for p in api.get("/api/plugins")}
    again = bool(tpl and tpl.get("id") in taken)
    if again:
        st.info("This template is already added. Give it a different Name to add another copy (for example a second GitHub server); you can rename it later.")
    name = st.text_input("Name", tpl["name"] if tpl else "", key=f"n-{key}")
    icon = st.text_input("Icon", tpl["icon"] if tpl else "", key=f"i-{key}")
    over, g_secrets = _guided(seed_cfg, key)
    with st.expander("Advanced: headers, env, raw JSON, extra secrets"):
        cfg = st.text_area("Config (JSON)", json.dumps(seed_cfg, indent=2), height=240, key=f"c-{key}",
                           help="Use ${SECRET_NAME} placeholders in headers/env.")
        default_secrets = "\n".join(f"{s}=" for s in (tpl or {}).get("secrets", []) if s != "CLIENT_SECRET")
        sec = st.text_area("Extra secrets (NAME=value per line)", default_secrets, key=f"s-{key}")
    body = None
    parsed = _parse_json("Config", cfg)
    if parsed is not None and name:
        body = {"name": name, "icon": icon, "adapter": (tpl or {}).get("adapter"),
                "id": _new_id((tpl or {}).get("id"), name, taken), "source": "catalog" if tpl else "custom",
                "config": {**parsed, **over},
                "secrets": {k: v for k, v in {**_secrets(sec), **g_secrets}.items() if v}}
    c1, c2 = st.columns(2)
    if c1.button("Test connection", disabled=body is None):
        try:
            r = api.post("/api/plugins/test", body)
            if r["status"] == "ready":
                st.success(f"Connected · {len(r['tools'])} tools")
                st.dataframe(r["tools"], use_container_width=True)
            else:
                st.error(r["error"])
        except api.ApiError as e:
            st.error(e.detail)
    if c2.button("Save & enable", type="primary", disabled=body is None):
        try:
            api.post("/api/plugins", body)
            notify.success("Integration added. The side menu has been updated.", rerun=True)
        except api.ApiError as e:
            st.error(e.detail)


def _general():
    st.caption("Application settings are stored in the database (secrets encrypted). Nothing needs a .env file.")
    items = [it for it in api.get("/api/settings") if it["key"] not in ("anthropic_api_key", "llm_model", "llm_provider")]
    values = {}
    for it in items:
        k, label = it["key"], it["label"]
        if it["type"] == "bool":
            values[k] = st.toggle(label, bool(it["value"]), key=f"gs-{k}", help=it["help"])
        elif it["secret"]:
            st.markdown(f"{label} · {':green[● set]' if it['has_value'] else ':gray[● not set]'}")
            v = st.text_input(f"{label} (blank = keep)", type="password", key=f"gs-{k}", label_visibility="collapsed")
            if v:
                values[k] = v
        elif it["type"] in ("int", "float"):
            num = float if it["type"] == "float" else int
            values[k] = st.number_input(label, value=num(it["value"]), key=f"gs-{k}", help=it["help"])
        else:
            values[k] = st.text_input(label, it["value"] or "", key=f"gs-{k}", help=it["help"])
    if st.button("Save settings", type="primary"):
        try:
            api.put("/api/settings", {"values": values})
            notify.success("Settings saved")
        except api.ApiError as e:
            st.error(e.detail)


def _llm_fields(p: dict, fields: list) -> dict:
    values = {}
    for f in fields:
        key = f"llm-{p['id']}-{f['name']}"
        label = f["label"] + (" *" if f["required"] else "")
        saved = f["name"] in p["secrets_set"]
        current = p["values"].get(f["name"], f["default"])
        if f["kind"] == "secret":
            values[f["name"]] = st.text_input(label + (" (saved, blank = keep)" if saved else ""), type="password", key=key, help=f["help"])
        elif f["kind"] == "bool":
            values[f["name"]] = "true" if st.toggle(label, str(current).lower() == "true", key=key, help=f["help"]) else "false"
        elif f["kind"] == "textarea":
            values[f["name"]] = st.text_area(label, current or "", key=key, help=f["help"], placeholder=f["placeholder"], height=100)
        else:
            values[f["name"]] = st.text_input(label, current or "", key=key, help=f["help"], placeholder=f["placeholder"])
    return values


def _llm():
    """Generic: the form is built from whatever fields each provider adapter declares."""
    st.caption("The model used by Chat and Summaries. Pick a provider, enter its settings, test it, then save. Settings are "
               "kept per provider; keys are stored in the credential store.")
    state = api.get("/api/llm")
    providers = {p["id"]: p for p in state["providers"]}
    ids = list(providers)
    choice = st.selectbox("Provider", ids, index=ids.index(state["active"]) if state["active"] in ids else 0,
                          format_func=lambda i: providers[i]["label"] + (" (active)" if i == state["active"] else ""), key="llm-provider")
    p = providers[choice]
    st.caption(p["description"])
    values = _llm_fields(p, p["fields"])
    with st.expander("Advanced: company CA certificate, TLS, extra headers"):
        values.update({k: v for k, v in _llm_fields(p, [f for f in p["common_fields"] if f["name"] not in values]).items()})
    body = {"provider": choice, "values": values}
    c1, c2 = st.columns(2)
    if c1.button("Test connection", key="llm-test"):
        try:
            with st.spinner("Asking the model..."):
                r = api.post("/api/llm/test", body, timeout=120)
            st.success(f"Connected. The model replied: {r['reply']}")
        except api.ApiError as e:
            st.error(e.detail)
    if c2.button("Save & use", type="primary", key="llm-save"):
        try:
            api.put("/api/llm", body)
            notify.success(f"Now using {p['label']}", rerun=True)
        except api.ApiError as e:
            st.error(e.detail)


def _words(text: str) -> list[str]:
    return [w.strip() for w in text.replace(",", " ").split() if w.strip()]


def _skills():
    """Skills are playbooks the assistant follows for a kind of task. Edit the built-in ones or add your own."""
    st.caption("A skill is a playbook for a kind of task, for example closing Jira issues. The assistant picks the skills a "
               "request matches, and only their instructions are given to the model. Edit a built-in skill to match your "
               "team's way of working, switch one off, or add your own.")
    skills = api.get("/api/skills")
    for k in skills:
        tag = "built-in" if k["builtin"] else "custom"
        flags = ("" if k["enabled"] else " · off") + (" · edited" if k["overridden"] else "")
        with st.expander(f"{k['title']}  ·  {tag}{flags}"):
            key = k["id"]
            enabled = st.toggle("Enabled", k["enabled"], key=f"sk-en-{key}")
            title = st.text_input("Title", k["title"], key=f"sk-ti-{key}")
            desc = st.text_input("When to use it (the router reads this)", k["description"], key=f"sk-de-{key}")
            applies = st.text_input("Applies to (words in the integration id, or * for any)", ", ".join(k["applies_to"]), key=f"sk-ap-{key}",
                                    help="For example: jira, atlassian. The skill is offered only while a matching integration is connected.")
            text = st.text_area("Instructions", k["instructions"], height=240, key=f"sk-in-{key}")
            c1, c2, _ = st.columns([1, 1, 4])
            if c1.button("Save", type="primary", key=f"sk-sv-{key}"):
                try:
                    api.put(f"/api/skills/{key}", {"title": title, "description": desc, "instructions": text,
                                                   "applies_to": _words(applies) or ["*"], "enabled": enabled})
                    notify.success("Skill saved", rerun=True)
                except api.ApiError as e:
                    st.error(e.detail if isinstance(e.detail, str) else "Invalid input: check the lengths of the fields")
            if (k["builtin"] and k["overridden"]) or not k["builtin"]:
                if c2.button("Reset to original" if k["builtin"] else "Delete", key=f"sk-rm-{key}"):
                    api.delete(f"/api/skills/{key}")
                    notify.success("Skill reset" if k["builtin"] else "Skill deleted", rerun=True)
    with st.expander("Add a skill"):
        sid = st.text_input("Id (lowercase letters, digits, dashes)", key="sk-new-id", placeholder="weekly-status")
        title = st.text_input("Title", key="sk-new-title")
        desc = st.text_input("When to use it (min. 10 characters)", key="sk-new-desc", placeholder="Write my weekly status update")
        applies = st.text_input("Applies to", "*", key="sk-new-ap")
        text = st.text_area("Instructions (min. 10 characters)", height=200, key="sk-new-in")
        if st.button("Add skill", type="primary", key="sk-new-add"):
            try:
                api.put(f"/api/skills/{sid.strip()}", {"title": title, "description": desc, "instructions": text,
                                                       "applies_to": _words(applies) or ["*"], "enabled": True})
                notify.success("Skill added", rerun=True)
            except api.ApiError as e:
                st.error(e.detail if isinstance(e.detail, str) else "Invalid input: check the lengths of the fields")


def _credstore():
    """Generic: the form is built from whatever fields each credential-store adapter declares."""
    st.caption("Where credentials (MCP tokens, OAuth tokens, API keys) are saved. Choose a store, enter its "
               "settings, test it, then switch. Existing credentials can be moved across automatically.")
    state = api.get("/api/credential-store")
    stores = {x["id"]: x for x in state["stores"]}
    active = state["active"]
    h = state["health"]
    st.markdown(f"Active store: **{stores[active]['label']}** · "
                + (":green[● healthy]" if h["ok"] else f":red[● {h['error']}]")
                + f" · {state['refs']} credential set(s) stored")

    ids = list(stores)
    choice = st.selectbox("Credential store", ids, index=ids.index(active), format_func=lambda i: stores[i]["label"])
    spec = stores[choice]
    st.caption(spec["description"])

    values = {}
    for f in spec["fields"]:
        key = f"cs-{choice}-{f['name']}"
        label = f["label"] + (" *" if f["required"] else "")
        saved = choice == active and f["name"] in state["secrets_set"]
        current = state["config"].get(f["name"], f["default"]) if choice == active else f["default"]
        if f["secret"]:
            v = st.text_input(label + (" (saved, blank = keep)" if saved else ""), type="password", key=key, help=f["help"])
        elif f["kind"] == "bool":
            v = "true" if st.toggle(label, str(current).lower() == "true", key=key, help=f["help"]) else "false"
        elif f["kind"] == "select":
            opts = f["options"]
            v = st.selectbox(label, opts, index=opts.index(current) if current in opts else 0, key=key, help=f["help"])
        else:
            v = st.text_input(label, current or "", key=key, help=f["help"])
        values[f["name"]] = v

    migrate = st.checkbox("Move existing credentials into this store", True,
                          help="Copies and verifies every credential first. Untick only if you will re-enter them.")
    remove_old = st.checkbox("Remove them from the previous store afterwards", True, disabled=not migrate)
    body = {"store": choice, "values": values, "migrate": migrate, "remove_from_old": remove_old}
    c1, c2 = st.columns(2)
    if c1.button("Test connection", key="cs-test"):
        try:
            api.post("/api/credential-store/test", body)
            st.success("Connection works: wrote, read back and deleted a test value.")
        except api.ApiError as e:
            st.error(e.detail)
    if c2.button("Save & switch" if choice != active else "Save settings", type="primary", key="cs-save"):
        try:
            r = api.put("/api/credential-store", body)
            notify.success(f"Now using {stores[choice]['label']}. Moved {r['moved']} credential set(s)"
                           + (" and removed them from the previous store." if r["removed_from_old"] else "."), rerun=True)
        except api.ApiError as e:
            st.error(e.detail)


def render():
    st.title("Integrations")
    plugins = api.get("/api/plugins")
    t1, t2, t3, t6, t4, t5 = st.tabs(["Installed", "Add MCP", "LLM", "Skills", "General", "Credential store"])
    with t1:
        _installed(plugins)
    with t2:
        _add()
    with t3:
        _llm()
    with t6:
        _skills()
    with t4:
        _general()
    with t5:
        _credstore()
