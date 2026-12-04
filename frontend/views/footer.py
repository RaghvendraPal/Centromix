"""The left menu has three parts: the app name at the top and the copyright notice at the bottom stay where they are, and the menu items
between them scroll. The notice is the same text as on the sign-in page, shown once here instead of on every page, so it can never
overlap a page (the chat page is exactly one screen high)."""
import html

import streamlit as st

from core import legal

NAVY = "#0D274D"  # the sidebar colour (see .streamlit/config.toml)
STYLE = f"""<style>
/* will-change makes the sidebar the reference for position:fixed, so the notice is as wide as the sidebar, whatever its width */
[data-testid="stSidebar"]{{will-change:transform}}
[data-testid="stSidebarHeader"]{{position:sticky;top:0;z-index:6;background:{NAVY}}}
[data-testid="stSidebarUserContent"]{{padding-bottom:7.5rem !important}}
.st-key-sidebar_legal{{position:fixed !important;left:0;right:0;bottom:0;z-index:6;margin:0 !important;background:{NAVY};height:auto !important;flex:none !important;display:block !important;padding:.9rem .9rem .8rem;border-top:1px solid #3A5A82}}
.st-key-sidebar_legal [data-testid="stMarkdownContainer"],.st-key-sidebar_legal [data-testid="stMarkdownContainer"] *{{font-size:.875rem !important;line-height:1.4 !important;color:#8FA6C4;text-align:center;margin:0 !important}}
[data-testid="stLayoutWrapper"]:has(> .st-key-sidebar_legal){{margin-top:0 !important}}
</style>"""


def render() -> None:
    """Call inside `with st.sidebar:`; pins the notice to the bottom of the left menu and the app name to its top."""
    st.markdown(STYLE, unsafe_allow_html=True)
    with st.container(key="sidebar_legal"):
        st.markdown(f"<div>{html.escape(legal.notice())}</div>", unsafe_allow_html=True)
