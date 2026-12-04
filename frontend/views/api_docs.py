"""Embeds the Swagger UI (served by the API at /docs, same origin through the proxy) inside the app."""
import os

import streamlit as st
import streamlit.components.v1 as components


def render():
    base = os.getenv("PUBLIC_URL", "").rstrip("/")  # empty in plain local runs: relative URLs still work
    st.title("API docs")
    st.caption("Interactive reference for the REST API (OpenAPI 3). To try a request: open **POST /api/auth/login**, "
               "*Try it out*, copy the `access_token`, then click **Authorize** and paste it.")
    c1, c2, _ = st.columns([1.3, 1.3, 4])
    c1.link_button("Open in new tab", f"{base}/docs", icon=":material/open_in_new:")
    c2.link_button("OpenAPI JSON", f"{base}/openapi.json", icon=":material/download:")
    components.iframe(f"{base}/docs", height=1100, scrolling=True)
