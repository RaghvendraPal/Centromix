import streamlit as st

from core import notify, oauth_notice, session, theme
from core.legal import APP_NAME
from core.navigation import build_pages, load_plugins
from views import auth, footer, notifications, remi, profile_menu, session_watch

st.set_page_config(page_title=APP_NAME, page_icon=":material/hub:", layout="wide")
theme.apply()
session.restore()
notify.show()  # confirmation queued by the previous run (e.g. "Settings saved"), also on the sign-in page

if not session.is_authed():
    with st.sidebar:
        session.flush_cookie()
    st.navigation([st.Page(auth.render, title="Sign in", url_path="login")], position="hidden").run()
    st.stop()

oauth_notice.capture()  # result of an OAuth sign-in (the provider just sent the browser back)

st.logo("assets/logo.svg", icon_image="assets/icon.svg", size="large")
plugins = load_plugins()
nav = st.navigation(build_pages(plugins))
with st.sidebar:
    session.flush_cookie()
    session_watch.watch()
    footer.render()  # the copyright notice at the bottom of the left menu, as on the sign-in page
profile_menu.apply_appearance()
profile_menu.render(st.session_state.get("_pages"))  # top right: profile, appearance, sign out
notifications.watch((st.session_state.get("_pages") or {}).get("attention"))  # the bell next to it, toasts, the count in the tab title
st.session_state["_page"] = nav.url_path  # which page is open (Remi refreshes the AI Assistant screen when it answers there)
remi.widget((st.session_state.get("_pages") or {}).get("chat"))  # Remi, the voice assistant: a microphone on every page
oauth_notice.render()  # banner with the reason when a sign-in failed, until dismissed
nav.run()
