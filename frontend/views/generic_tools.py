"""Works for ANY plugin: lists its MCP tools and lets you call one with JSON args."""
import json

import streamlit as st

from core import api_client as api


def render(plugin: dict):
    st.title(f"{plugin['icon']} {plugin['name']} · Tools")
    if plugin["status"] != "ready":
        st.warning(f"Status: **{plugin['status']}** {plugin.get('error') or ''}")
        return
    tools = api.get(f"/api/plugins/{plugin['id']}/tools")
    name = st.selectbox("Tool", [t["name"] for t in tools])
    tool = next(t for t in tools if t["name"] == name)
    st.write(tool["description"])
    with st.expander("Input schema"):
        st.json(tool["input_schema"])
    args = st.text_area("Arguments (JSON)", "{}", key=f"args-{plugin['id']}-{name}")
    risky = not tool["read_only"]
    confirm = st.checkbox("I confirm this may change data", key=f"cf-{plugin['id']}-{name}") if risky else True
    if st.button("Run", disabled=not confirm):
        try:
            res = api.post(f"/api/plugins/{plugin['id']}/tools/{name}/call",
                           {"args": json.loads(args or "{}"), "confirm": confirm})
            (st.error if res["is_error"] else st.success)("Done")
            st.json(res["json"]) if res["json"] is not None else st.code(res["text"])
        except (api.ApiError, ValueError) as e:
            st.error(getattr(e, "detail", e))
