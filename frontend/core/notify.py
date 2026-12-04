"""Short pop-up confirmations (toasts) that disappear on their own, instead of messages that stay on the page.

A plain `st.success(...)` followed by `st.rerun()` is wiped before anyone sees it, so a confirmation that is followed
by a rerun is queued and shown at the very start of the next run (`show()`, called from app.py)."""
import streamlit as st

ICONS = {"success": ":material/check_circle:", "info": ":material/info:", "warning": ":material/warning:"}
_KEY = "_flash"


def toast(message: str, kind: str = "success") -> None:
    st.toast(message, icon=ICONS[kind])


def success(message: str, rerun: bool = False) -> None:
    """Confirm an action. Use rerun=True when the page must be refreshed (new data, new menu entries...)."""
    if rerun:
        st.session_state[_KEY] = (message, "success")
        st.rerun()
    toast(message)


def show() -> None:
    """Show the confirmation queued by the previous run, if any. Call once per run, before the page renders."""
    item = st.session_state.pop(_KEY, None)
    if item:
        toast(*item)
