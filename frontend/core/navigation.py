"""Side menu = f(plugged-in MCPs). Rebuilt on every run from GET /api/plugins."""
import inspect

import streamlit as st

from core import api_client as api
from core.integrations import discover
from core import session
from views import about, account, api_docs, attention, chat, focus, generic_tools, settings, users


# Material icons (no emoji). Unknown pages fall back to a neutral icon.
ICONS = {"webex_spaces": ":material/forum:", "webex_mentions": ":material/alternate_email:",
         "webex_summaries": ":material/summarize:", "generic_tools": ":material/build:", "jira_issues": ":material/assignment:", "webex_meetings_page": ":material/videocam:",
         "github_repos": ":material/folder_copy:", "github_prs": ":material/merge_type:", "github_reviews": ":material/rate_review:"}


ADMIN_PAGES = ("jira_issues", "webex_meetings_page", "github_repos", "github_prs", "github_reviews")


def build_pages(plugins: list[dict]) -> dict:
    rich = discover()
    chat_page = st.Page(chat.render, title="AI Assistant", icon=":material/smart_toy:", url_path="chat", default=True)
    pages = {"Hub": [chat_page]}
    st.session_state["_pages"] = {"chat": chat_page}  # for st.switch_page from other views
    if session.is_admin():  # the integrations' logins belong to the admin, so the attention list does too
        att = st.Page(attention.render, title="Attention", icon=":material/notifications_active:", url_path="attention")
        pages["Hub"].append(att)
        st.session_state["_pages"]["attention"] = att
        pages["Focus View"] = [
            st.Page(focus.projects, title="Projects & Spaces", icon=":material/folder:", url_path="focus-projects"),
            st.Page(focus.activity, title="Activity Feed", icon=":material/notifications:", url_path="focus-activity"),
            st.Page(focus.briefing, title="Daily Briefing", icon=":material/summarize:", url_path="focus-briefing"),
        ]
    for p in plugins:
        if not p["enabled"]:
            continue
        items = []
        for m in p["menu"]:
            if m["page"] in ADMIN_PAGES and not session.is_admin():  # these logins belong to the admin who connected them
                continue
            if m["page"] == "generic_tools":
                fn = lambda p=p: generic_tools.render(p)  # noqa: E731
            elif m["page"] in rich:
                fn = rich[m["page"]]
                if inspect.signature(fn).parameters:  # pages that serve several copies of one integration (two GitHub servers) get their id
                    fn = lambda p=p, f=fn: f(p["id"])  # noqa: E731
            else:
                continue
            items.append(st.Page(fn, title=m["label"], icon=ICONS.get(m["page"], ":material/widgets:"),
                                 url_path=f"{p['id']}-{m['page']}"))
        if items:
            pages[p["name"]] = items
    acct = st.Page(account.render, title="My profile", icon=":material/person:", url_path="account")
    st.session_state["_pages"]["account"] = acct
    pages["Account"] = [acct]
    if session.is_admin():
        pages["Admin"] = [st.Page(settings.render, title="Integrations", icon=":material/settings:", url_path="settings"),
                          st.Page(users.render, title="Users", icon=":material/group:", url_path="users")]
    # Resources comes last, right after Users (or after My account for non-admins)
    pages["Resources"] = [st.Page(about.render, title="How it works", icon=":material/account_tree:", url_path="how-it-works"),
                          st.Page(api_docs.render, title="API docs", icon=":material/api:", url_path="api-docs")]
    return pages


def load_plugins() -> list[dict]:
    try:
        return api.get("/api/plugins")
    except api.ApiError as e:
        st.error(f"Backend error: {e.detail}")
        return []
