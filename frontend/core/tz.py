"""The time zone times are shown in: the browser's, detected automatically. Streamlit passes it on with every request; when it does not,
a tiny invisible component reads it from the browser. Only when neither works are times shown in UTC (and they say so: every time
carries its zone, such as IST or UTC)."""
import logging
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import streamlit as st

log = logging.getLogger(__name__)
_FOUND = "_browser_tz"
_detect = None


def _component():
    global _detect
    if _detect is None:
        import streamlit.components.v1 as components
        _detect = components.declare_component("browser_tz", path=str(Path(__file__).resolve().parent.parent / "components" / "browser_tz"))
    return _detect


def _valid(name: str | None) -> bool:
    try:
        return bool(name) and bool(ZoneInfo(name))
    except Exception:  # noqa: BLE001
        return False


def browser() -> str | None:
    """The browser's IANA time zone name (Asia/Kolkata), or None when it cannot be found."""
    try:
        ctx = st.context.timezone
    except Exception:  # noqa: BLE001
        ctx = None
    if _valid(ctx):
        return ctx
    if st.session_state.get(_FOUND):
        return st.session_state[_FOUND]
    try:
        found = _component()(key="browser_tz_detect", default=None)  # the value arrives with the rerun the component triggers
    except Exception as e:  # noqa: BLE001
        log.info("browser time zone detection is not available: %s", e)
        return None
    if _valid(found):
        st.session_state[_FOUND] = found
        return found
    return None


def name() -> str:
    return browser() or "UTC"


def zone() -> ZoneInfo:
    return ZoneInfo(name())


def label(d: datetime) -> str:
    """The abbreviation of the zone of a time (IST, PDT...), or its offset when the zone has no abbreviation."""
    out = d.strftime("%Z")
    return out if out and out[0] not in "+-" else f"UTC{d.strftime('%z')[:3]}:{d.strftime('%z')[3:]}"
