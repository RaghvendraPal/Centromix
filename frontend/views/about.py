from pathlib import Path

import streamlit as st

from content import about as C
from core import session

_SVG = Path(__file__).resolve().parent.parent / "static" / "diagrams"
OVERVIEW = "Overview"
STYLE = """<style>
.block-container{max-width:none !important;padding-left:1.5rem !important;padding-right:1.5rem !important}
</style>"""


def sections() -> list[tuple[str, list[str]]]:
    """Categories visible to this user (operations diagrams are for admins)."""
    admin = session.is_admin()
    out = [(name, [i for i in ids if admin or i not in C.ADMIN_ONLY]) for name, ids in C.CATEGORIES]
    return [(n, ids) for n, ids in out if ids]


@st.dialog("Diagram", width="large")
def _full(diagram_id: str):
    d = C.DIAGRAMS[diagram_id]
    st.subheader(d["title"])
    st.image(str(_SVG / f"{diagram_id}.svg"), use_container_width=True)


def _show(diagram_id: str, order: list[str]):
    d = C.DIAGRAMS[diagram_id]
    i = order.index(diagram_id)
    st.subheader(d["title"])
    st.caption(d["summary"])
    st.image(str(_SVG / f"{diagram_id}.svg"), use_container_width=True)
    left, mid, right = st.columns([1, 1, 4])
    if left.button("Previous", icon=":material/arrow_back:", disabled=i == 0, key="about_prev"):
        st.session_state["about_pick"] = order[i - 1]
        st.rerun()
    if mid.button("Next", icon=":material/arrow_forward:", disabled=i == len(order) - 1, key="about_next"):
        st.session_state["about_pick"] = order[i + 1]
        st.rerun()
    if right.button("Open large", icon=":material/open_in_full:", key="about_full"):
        _full(diagram_id)
    st.markdown("**What this diagram shows**")
    st.markdown("\n".join(f"- {b}" for b in d["bullets"]))


def render():
    st.markdown(STYLE, unsafe_allow_html=True)
    st.title("How it works")
    st.caption("The concept of Centromix and every diagram behind it. These pages are static and change only when a feature changes.")
    secs = sections()
    order = [i for _, ids in secs for i in ids]
    if st.session_state.get("about_pick") not in [OVERVIEW, *order]:
        st.session_state["about_pick"] = OVERVIEW
    nav, body = st.columns([1, 5], gap="large")
    with nav:
        with st.container(key="about_nav"):
            if st.button(OVERVIEW, icon=":material/lightbulb:", key="about_overview", use_container_width=True,
                         type="primary" if st.session_state["about_pick"] == OVERVIEW else "secondary"):
                st.session_state["about_pick"] = OVERVIEW
                st.rerun()
            for name, ids in secs:
                st.markdown(f"**{name}**")
                for i in ids:
                    if st.button(C.DIAGRAMS[i]["title"], key=f"about_{i}", use_container_width=True,
                                 type="primary" if st.session_state["about_pick"] == i else "secondary"):
                        st.session_state["about_pick"] = i
                        st.rerun()
    with body:
        pick = st.session_state["about_pick"]
        if pick == OVERVIEW:
            st.subheader(C.OVERVIEW_TITLE)
            st.markdown("\n".join(f"- {b}" for b in C.OVERVIEW))
            st.subheader(C.NAME_TITLE)
            st.markdown("\n".join(f"- {b}" for b in C.NAME_STORY))
            first = order[0]
            st.markdown("**The big picture**")
            st.image(str(_SVG / f"{first}.svg"), use_container_width=True)
            st.caption(f"{len(order)} diagrams are available in the list on the left.")
        else:
            _show(pick, order)
