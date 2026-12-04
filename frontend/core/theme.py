"""One place for the visual identity (neutral enterprise navy + blue). Change PALETTE here and in
.streamlit/config.toml to re-theme the whole app."""
import streamlit as st

PALETTE = {
    "blue": "#049FD9",       # primary accent
    "sky": "#00BCEB",
    "navy": "#0D274D",       # sidebar / hero background
    "navy2": "#14365F",
    "ink": "#1B2733",
    "muted": "#5B6B7B",
    "line": "#D5DCE4",
    "surface": "#F2F5F8",
    "green": "#6CC04A",
    "amber": "#FBAB18",
    "red": "#CF2030",
}
FONT = "'Helvetica Neue', Helvetica, Arial, sans-serif"

_CSS = f"""
<style>
html, body, .stApp, button, input, textarea, select {{ font-family: {FONT} !important; }}
.stApp {{ color: {PALETTE['ink']}; }}
/* page header: understated, left aligned, subtle rule */
h1 {{ font-size: 1.75rem !important; font-weight: 600 !important; letter-spacing: -.01em;
     padding-bottom: .55rem; border-bottom: 1px solid {PALETTE['line']}; margin-bottom: 1rem !important; }}
h2, h3 {{ font-weight: 600 !important; letter-spacing: -.005em; }}
.block-container {{ padding-top: 2.4rem !important; max-width: 1200px; }}  /* every page starts at the same top margin */
/* no spinning "running" icon behind the bell; a thin bar sweeps across the top of every page while something is being fetched or updated.
   Streamlit shows its status widget exactly while a run is in progress, so the bar follows it. It fades in after a moment, so quick refreshes stay calm. */
[data-testid="stStatusWidget"] {{ display: none !important; }}
.stApp:has([data-testid="stStatusWidget"])::before {{
  content: ""; position: fixed; top: 0; left: 0; width: 100%; height: 3px; z-index: 1000003; pointer-events: none;
  background: linear-gradient(90deg, transparent, {PALETTE['blue']} 35%, #6FD6F7 65%, transparent) no-repeat; background-size: 40% 100%;
  animation: vc-bar 1.1s linear infinite, vc-bar-in .25s ease .4s both; }}
@keyframes vc-bar {{ from {{ background-position: -45% 0; }} to {{ background-position: 145% 0; }} }}
@keyframes vc-bar-in {{ from {{ opacity: 0; }} to {{ opacity: 1; }} }}
@media (prefers-reduced-motion: reduce) {{ .stApp:has([data-testid="stStatusWidget"])::before {{ animation: vc-bar-in .25s ease .4s both; background-size: 100% 100%; }} }}
/* controls */
.stButton > button, .stFormSubmitButton > button, .stLinkButton > a {{
  border-radius: 4px; font-weight: 600; padding: .45rem 1rem; border: 1px solid {PALETTE['line']}; }}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primaryFormSubmit"] {{
  background: {PALETTE['blue']}; border-color: {PALETTE['blue']}; color: #fff; }}
.stButton > button[kind="primary"]:hover, .stFormSubmitButton > button[kind="primaryFormSubmit"]:hover {{
  background: #0388B8; border-color: #0388B8; }}
[data-testid="stTextInput"] input, [data-testid="stTextArea"] textarea, [data-baseweb="select"] > div {{
  border-radius: 4px; }}
[data-testid="stExpander"] {{ border: 1px solid {PALETTE['line']}; border-radius: 6px; background: #fff; }}
[data-testid="stExpander"] summary {{ font-weight: 600; }}
[data-baseweb="tab-list"] {{ gap: .25rem; border-bottom: 1px solid {PALETTE['line']}; }}
[data-baseweb="tab"] {{ font-weight: 600; }}
[data-testid="stDataFrame"] {{ border: 1px solid {PALETTE['line']}; border-radius: 6px; }}
[data-testid="stAlert"] {{ border-radius: 4px; }}
/* sidebar: dark navy, quiet nav */
[data-testid="stSidebar"] {{ border-right: 1px solid {PALETTE['navy2']}; }}
[data-testid="stSidebar"] h3 {{ font-size: 1.05rem; font-weight: 700; color: #fff; letter-spacing: .01em; }}
[data-testid="stSidebarNavSeparator"], [data-testid="stSidebar"] hr {{ border-color: {PALETTE['navy2']} !important; }}
/* a thin divider line under the sidebar's top header (the app name/logo) */
[data-testid="stSidebarHeader"] {{ border-bottom: 1px solid #3A5A82; padding-bottom: .9rem; margin-bottom: .6rem; }}
[data-testid="stSidebarNavLink"] {{ border-radius: 4px; }}
[data-testid="stSidebarNavLink"][aria-current="page"] {{ background: {PALETTE['navy2']}; box-shadow: inset 3px 0 0 {PALETTE['sky']}; }}
[data-testid="stSidebar"] .stButton > button {{ background: transparent; color: #EAF1F8; border: 1px solid #3A5A82; }}
[data-testid="stSidebar"] .stButton > button:hover {{ background: {PALETTE['navy2']}; border-color: {PALETTE['sky']}; }}
[data-testid="stSidebar"] .stButton > button[kind="primary"] {{ background: {PALETTE['blue']}; border-color: {PALETTE['blue']}; color: #fff; }}
footer {{ visibility: hidden; }}
/* no Deploy button anywhere: it publishes to Streamlit Community Cloud (also switched off by toolbarMode in .streamlit/config.toml) */
[data-testid="stAppDeployButton"] {{ display: none !important; }}
</style>
"""


# Dark = the page content is re-coloured by one SVG colour matrix: light surfaces become navy (like the sidebar), dark text becomes
# light, hues are kept (computed as out = lift + k * (1 - HueRotate180(in)), lift = #1A2D48, k = 0.9). The page background is set to
# a darker navy directly. The sidebar, the avatar and the Streamlit header are not filtered, so the navy sidebar stays exactly as it is.
DARK_BG = "#0B1A2E"
_MATRIX = ("0.5166 -1.2870 -0.1296 0 1.0020  -0.3834 -0.3870 -0.1296 0 1.0765  -0.3834 -1.2870 0.7704 0 1.1824  0 0 0 1 0")
_SVG = (f'<svg width="0" height="0" style="position:absolute" aria-hidden="true"><filter id="hub-dark" color-interpolation-filters="sRGB">'
        f'<feColorMatrix type="matrix" values="{_MATRIX}"/></filter></svg>')
_DARK = f"""
.stApp, [data-testid="stMain"], [data-testid="stHeader"], [data-testid="stBottom"] > div {{ background: {DARK_BG} !important; }}
[data-testid="stMainBlockContainer"] > [data-testid="stVerticalBlock"] > *:not(:has(.st-key-profile_menu)),
[data-baseweb="popover"] > div, [data-testid="stPopoverBody"], div[role="dialog"], [data-testid="stModal"] > div, [data-testid="stNotification"]
  {{ filter: url(#hub-dark); }}
[data-testid="stToolbar"] button, [data-testid="stMainMenu"] button, [data-testid="stToolbar"] svg {{ color: #D5E2F2 !important; fill: #D5E2F2 !important; }}
"""


def appearance(mode: str) -> None:
    """Light (default), dark, or follow the system's light/dark setting. Dark is made with an SVG colour filter, so it is an approximation."""
    if mode == "dark":
        st.markdown(_SVG + f"<style>{_DARK}</style>", unsafe_allow_html=True)
    elif mode == "system":
        st.markdown(_SVG + f"<style>@media (prefers-color-scheme: dark){{{_DARK}}}</style>", unsafe_allow_html=True)


def apply() -> None:
    st.markdown(_CSS, unsafe_allow_html=True)
