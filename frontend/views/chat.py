import base64
import html
import json
from datetime import datetime

import streamlit as st

from core import api_client as api

NAVY, SLATE = "#0B3D91", "#5B6B7F"

STYLE = """<style>
.st-key-chat_header h1{border-bottom:0 !important;padding-bottom:0 !important;margin-bottom:0 !important;font-size:1.6rem !important}
.st-key-new_chat{display:flex;justify-content:flex-end}
[data-testid="stMain"] hr{margin:.1rem 0 .15rem !important}  /* the line under the title sat too low */
.st-key-chat_header{position:relative;z-index:1000000}  /* above Streamlit's top bar, so the buttons always receive clicks */
/* use the whole page: wide, with a little breathing room at both edges */
.block-container{max-width:none !important;padding:2.4rem 1.5rem 1rem !important}  /* Streamlit's default 10rem bottom padding made the page itself scroll */
/* only the conversation (and the conversations list) scroll, never the page */
html,body,[data-testid="stApp"],[data-testid="stAppViewContainer"],[data-testid="stMain"],section.main{overflow:hidden !important}

/* conversations panel */
.st-key-chat_panel{background:#fff;border:1px solid #E3E9F2;border-radius:12px;padding:.75rem .7rem;
  height:calc(100vh - 335px + 1rem + 64px - 104px) !important;min-height:420px;overflow-y:auto !important;flex:none !important}
.st-key-chat_panel h4{font-size:.8rem !important;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#5B6B7F;margin:.1rem 0 .4rem !important;padding:0 !important}
.st-key-chat_panel details{border:0 !important;background:transparent !important}
.st-key-chat_panel summary{font-size:.72rem;font-weight:600;color:#7B8AA0;text-transform:uppercase;letter-spacing:.05em;padding:.35rem .2rem}
.st-key-chat_panel .stButton button{justify-content:flex-start !important;border:0 !important;background:transparent;box-shadow:none;
  font-size:.88rem;min-height:2.2rem;border-radius:8px}
.st-key-chat_panel .stButton button *{text-align:left !important;justify-content:flex-start !important}
.st-key-chat_panel .stButton button p{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.st-key-chat_panel .stButton button[kind="primary"]{background:#EAF1FB;color:#0B3D91;font-weight:600}
.st-key-chat_panel .stButton button:hover{background:#F1F5FA}

/* conversation */
.st-key-chat_input_row{height:64px !important;display:flex;align-items:center;padding-right:4.2rem}  /* room for the Remi icon in the corner */
.st-key-chat_msgs{height:calc(100vh - 335px - 104px) !important;min-height:300px;overflow-y:auto !important;flex:none !important;padding-right:.5rem}
[data-testid="stChatMessage"]{background:transparent;padding:.55rem .25rem;gap:.8rem}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]){background:#F3F6FB;border:1px solid #E3E9F2;border-radius:12px;padding:.65rem .9rem}
[data-testid^="stChatMessageAvatar"]{width:32px !important;height:32px !important;border-radius:50% !important;overflow:hidden}
[data-testid="stChatMessage"] p{line-height:1.55}
.chat-meta{color:#7B8AA0;font-size:.78rem;margin:.1rem 0 .35rem}
.st-key-chat_approval{border:1px solid #F0C36D !important;background:#FFFBF2;border-radius:12px;padding:.4rem .6rem}

/* welcome state: everything centred, cards read from the left */
.st-key-chat_welcome{padding-top:0}
.chat-welcome,.chat-welcome *{text-align:center !important}
.chat-badge{width:44px;height:44px;margin:0 auto .5rem;border-radius:12px;display:flex;align-items:center;justify-content:center;
  background:linear-gradient(135deg,#0B3D91,#2E7BD6);color:#fff;font-size:22px}
.chat-welcome h2{font-size:1.4rem !important;margin:.1rem 0 .25rem !important;border:0 !important;padding:0 !important;color:#14233A}
.chat-welcome p{color:#5B6B7F;max-width:36rem;margin:0 auto .7rem !important;font-size:.88rem !important}
[class*="st-key-sugg_"] button{min-height:56px;justify-content:flex-start !important;border:1px solid #D9E1EC;border-radius:12px;background:#fff;padding:.45rem 1rem;box-shadow:0 1px 2px rgba(20,35,58,.04)}
[class*="st-key-sugg_"] button *{text-align:left !important;justify-content:flex-start !important}
[class*="st-key-sugg_"] button:hover{border-color:#0B3D91;background:#F7FAFE}
.st-key-chat_attention{text-align:left;margin-bottom:.5rem;padding:.4rem .7rem !important;border-color:#F0C36D !important;background:#FFFBF2}
.chat-foot{text-align:center;color:#7B8AA0;font-size:.74rem;margin-top:.3rem}
</style>"""

SUGGESTIONS = [
    "Summarize my unread Webex conversations",
    "What Jira issues are assigned to me and what is blocked?",
    "Find recent messages that need a reply from me",
    "What needs my attention today across my tools?",
]
PROMPT_LIBRARY = {
    "Catch up": ["Summarize what I missed in my Webex spaces today", "List the decisions made in my busiest space this week"],
    "Work items": ["Show my open Jira issues ordered by priority", "Which of my issues changed status since yesterday?"],
    "Writing": ["Draft a short status update from my recent activity", "Draft a polite reply to the latest message in my newest space"],
}


def _now() -> datetime:
    return datetime.utcnow()


def _group(updated_at: str) -> str:
    try:
        d = datetime.fromisoformat(updated_at.replace("Z", "")).date()
    except ValueError:
        return "Older"
    days = (_now().date() - d).days
    return "Today" if days <= 0 else "Yesterday" if days == 1 else "Previous 7 days" if days < 8 else "Older"


def avatar(text: str, bg: str) -> str:
    """A small round badge (inline SVG) used instead of the default chat icons."""
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' width='64' height='64'><circle cx='32' cy='32' r='32' fill='{bg}'/>"
           f"<text x='32' y='42' font-family='Helvetica,Arial,sans-serif' font-size='26' font-weight='600' text-anchor='middle' "
           f"fill='#fff'>{text}</text></svg>")
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def initials(name: str) -> str:
    parts = [p for p in (name or "").replace("@", " ").replace(".", " ").split() if p]
    return ("".join(p[0] for p in parts[:2]) or "U").upper()


def human(tool: str) -> str:
    """`jira-bridge__jira_search` -> `Jira search`: the tool as a person would say it."""
    name = tool.split("__", 1)[-1].replace("-", " ").replace("_", " ").strip()
    return name[:1].upper() + name[1:]


def _tools_line(names: list[str]) -> None:
    uniq = list(dict.fromkeys(human(n) for n in names))
    shown = " · ".join(uniq[:6]) + (f" · +{len(uniq) - 6} more" if len(uniq) > 6 else "")
    st.markdown(f'<div class="chat-meta">Used {len(names)} tool call{"s" if len(names) != 1 else ""}: {html.escape(shown)}</div>', unsafe_allow_html=True)


def _route_line(route: dict) -> None:
    labels = route.get("labels") or []
    n = int(route.get("masked") or 0)
    shield = f" · {n} sensitive value{'s' if n != 1 else ''} masked before reaching the model" if n else ""
    if route.get("withheld"):
        shield += " · content of " + ", ".join(route["withheld"]) + " withheld from the model by data policy"
    if route.get("mode") == "masked":
        st.markdown(f'<div class="chat-meta">{html.escape(shield.removeprefix(" · ").capitalize())}</div>', unsafe_allow_html=True)
        return
    if route.get("mode") == "fallback":
        text = "Router unavailable: used every integration"
    elif labels:
        text = "Handled by " + " · ".join(labels)
        if route.get("skill_labels"):
            text += " · Skill: " + ", ".join(route["skill_labels"])
    else:
        text = "Answered directly, no tools needed"
    why = f" — {route['reason']}" if route.get("reason") else ""
    st.markdown(f'<div class="chat-meta">{html.escape(text + why + shield)}</div>', unsafe_allow_html=True)


def _show(messages, routes, me):
    ai = avatar("AI", NAVY)
    tools: list[str] = []  # tool calls waiting to be shown with the answer that follows them
    for i, m in enumerate(messages):
        if isinstance(m["content"], str):
            if m["role"] == "user":
                with st.chat_message("user", avatar=me):
                    st.markdown(m["content"])
                if routes.get(str(i)):
                    _route_line(routes[str(i)])
            else:
                st.chat_message("assistant", avatar=ai).write(m["content"])
        elif m["role"] == "assistant":
            tools += [b["name"] for b in m["content"] if b["type"] == "tool_use"]
            text = [b["text"] for b in m["content"] if b["type"] == "text" and b["text"]]
            if text:
                with st.chat_message("assistant", avatar=ai):
                    if tools:
                        _tools_line(tools)
                        tools = []
                    st.markdown("\n\n".join(text))


FIRST = ("issue_key", "issuekey", "key", "id", "issueidorkey", "projectkey", "project", "roomid", "space", "space_id", "title", "summary", "name")


def label(key: str) -> str:
    """`issue_key` -> `Issue key`."""
    text = " ".join(key.replace("_", " ").replace("-", " ").split())
    return text[:1].upper() + text[1:]


def _fields(args: dict) -> list[tuple[str, str]]:
    """The values of a change as (label, text), the ones that identify what is changed first."""
    rows = []
    for k, v in (args or {}).items():
        v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=2)
        rows.append((k, v if len(v) <= 2000 else v[:2000] + "\n…(shortened)"))
    rows.sort(key=lambda r: (0 if r[0].lower() in FIRST else 1))
    return [(label(k), v) for k, v in rows]


def _approval(sid, pending, provider):
    n = len(pending)
    with st.container(border=True, key="chat_approval"):
        st.markdown(f"**Approval needed** · {n} change{'s' if n != 1 else ''}")
        st.caption("The assistant wants to make the change below. Nothing is changed until you approve.")
        for i, p in enumerate(pending, 1):
            title = p.get("title") or human(p["tool"])
            st.markdown(f"**{i}. {title}** · {p['plugin'].replace('-bridge', '').replace('-', ' ').title()}" if n > 1
                        else f"**{title}** · {p['plugin'].replace('-bridge', '').replace('-', ' ').title()}")
            fields = _fields(p["args"])
            if not fields:
                st.caption("No further details.")
            for name, value in fields:
                name_col, value_col = st.columns([1, 5], vertical_alignment="top")
                name_col.caption(name)
                value_col.code(value, language=None, wrap_lines=True)
            if p.get("destructive"):
                st.warning("This removes or deletes data and may not be possible to undo.")
        _, deny, approve = st.columns([6, 1.3, 1.6])
        for col, text, ok, kind in ((deny, "Deny", False, "secondary"), (approve, "Approve all" if n > 1 else "Approve", True, "primary")):
            if col.button(text, type=kind, key=f"chat_{'approve' if ok else 'deny'}", use_container_width=True):
                try:
                    _send(sid, approve=ok, provider=provider)
                except api.ApiError as e:
                    st.session_state["chat_error"] = e.detail
                st.rerun()


def _open(sid):
    st.session_state["chat_sid"] = sid
    st.session_state.pop("chat_error", None)


def _new_chat():
    """Start from a blank conversation: forget the open one and anything half-done (an unsent prompt, an error)."""
    for key in ("chat_sid", "chat_error", "chat_lost", "chat_prompt"):
        st.session_state.pop(key, None)
    st.session_state["chat_sid"] = None


def _scroll_to_latest(token=""):
    """Keep the newest message in view: the conversation is the only thing that scrolls. `token` changes whenever the conversation does, so the
    script is different each time and runs again (an identical script would be kept as it is and never re-run)."""
    try:
        import streamlit.components.v1 as components
        components.html("<script>/*" + str(token).replace("*/", "") + "*/"
                        "(function(){var d=window.parent.document;function go(){var el=d.querySelector('.st-key-chat_msgs');if(el){el.scrollTop=el.scrollHeight;}}"
                        "go();[60,200,500,1200].forEach(function(t){setTimeout(go,t);});"  # the page may still be drawing the new messages
                        "})();</script>", height=0)
    except Exception:  # noqa: BLE001  (cosmetic: never break the page for it)
        pass


def _ask(text):  # a suggestion or library prompt was clicked: send it as if typed
    st.session_state["chat_prompt"] = text


def _delete(sid):
    try:
        api.delete(f"/api/chat/sessions/{sid}")
    except api.ApiError as e:
        st.session_state["chat_error"] = e.detail
        return
    if st.session_state.get("chat_sid") == sid:
        st.session_state["chat_sid"] = None


def _sessions_panel(sessions, current):
    with st.container(key="chat_panel"):
        st.markdown("#### Conversations")
        if not sessions:
            st.caption("Your conversations are saved here.")
        groups: dict[str, list] = {}
        for s in sessions:
            groups.setdefault(_group(s["updated_at"]), []).append(s)
        for label in ("Today", "Yesterday", "Previous 7 days", "Older"):
            if label not in groups:
                continue
            with st.expander(label, expanded=label != "Older"):
                for s in groups[label]:
                    title, trash = st.columns([5, 1], vertical_alignment="center")
                    title.button(s["title"], key=f"chat_open_{s['id']}", use_container_width=True, on_click=_open, args=(s["id"],),
                                 type="primary" if s["id"] == current else "secondary")
                    trash.button("", icon=":material/delete_outline:", key=f"chat_del_{s['id']}", help="Delete this conversation",
                                 on_click=_delete, args=(s["id"],))


def _attention_panel():
    """The top few items from the attention list, for admins (the list is built from their integrations' logins)."""
    try:
        status, items = api.get("/api/attention/status"), api.get("/api/attention")
    except api.ApiError:
        return
    if not status["enabled"] or not items:
        return
    with st.container(border=True, key="chat_attention"):
        head, link = st.columns([4, 1], vertical_alignment="center")
        head.markdown(f"**Needs your attention** · {status['open']} open" + (f", {status['new']} new" if status["new"] else ""))
        if link.button("View all", key="att_view_all", use_container_width=True):
            page = (st.session_state.get("_pages") or {}).get("attention")
            if page:
                st.switch_page(page)
        for it in items[:3]:
            st.markdown(f"- **{html.escape(it['title'])}**  \n  <span class='chat-meta'>{html.escape(it['why'] or it['detail'])}</span>", unsafe_allow_html=True)


def _welcome():
    with st.container(key="chat_welcome"):
        st.markdown('<div class="chat-welcome"><div class="chat-badge">✦</div><h2>How can I help today?</h2>'
                    "<p>Ask about anything across your connected tools. I can make mistakes, so check important results. "
                    "Anything that changes data asks for your approval first.</p></div>", unsafe_allow_html=True)
        _attention_panel()
        for row in (SUGGESTIONS[:2], SUGGESTIONS[2:]):
            cols = st.columns(2)
            for col, text in zip(cols, row):
                col.button(text, key=f"sugg_{SUGGESTIONS.index(text)}", use_container_width=True, on_click=_ask, args=(text,))


def _send(sid, spinner: bool = True, **body):
    """Ask the assistant. Anything that takes a while shows "Thinking..." (the caller shows it itself when `spinner` is off)."""
    if not spinner:
        return api.post(f"/api/chat/sessions/{sid}/send", body, timeout=300)
    with st.spinner("Thinking..."):
        return api.post(f"/api/chat/sessions/{sid}/send", body, timeout=300)


def _me() -> str:
    try:
        from core import session
        u = session.user() or {}
        return avatar(initials(u.get("display_name") or u.get("email") or "U"), "#5B6B7F")
    except Exception:  # noqa: BLE001
        return avatar("U", "#5B6B7F")


def render():
    providers = api.get("/api/chat/providers")
    sessions = api.get("/api/chat/sessions")
    sid = st.session_state.get("chat_sid")
    if sid and sid not in {s["id"] for s in sessions}:  # deleted elsewhere
        sid = st.session_state["chat_sid"] = None
    session = api.get(f"/api/chat/sessions/{sid}") if sid else None
    me = _me()

    st.markdown(STYLE, unsafe_allow_html=True)
    # header row: title on the left, model picker and "New chat" button at the top-right corner
    with st.container(key="chat_header"):
        title_col, pick_col, btn_col = st.columns([7, 2.4, 1.3], vertical_alignment="center")
        title_col.title("AI Assistant")
        ids = [p["id"] for p in providers]
        labels = {p["id"]: p["label"] for p in providers}
        if ids:
            want = (session or {}).get("provider") or st.session_state.get("chat_provider_pref")
            if st.session_state.get("chat_provider_for") != sid:  # a different session: show its provider
                st.session_state["chat_provider"] = want if want in ids else ids[0]
                st.session_state["chat_provider_for"] = sid
            provider = pick_col.selectbox("Model", ids, key="chat_provider", format_func=labels.get,
                                          label_visibility="collapsed", help="Which model answers in this conversation. You can switch at any time.")
            st.session_state["chat_provider_pref"] = provider
        else:
            provider = None
        btn_col.button("New chat", icon=":material/add_comment:", key="new_chat", help="Start a new conversation: clears the current one",
                       use_container_width=True, on_click=_new_chat)
    st.divider()

    if not providers:
        st.warning("No LLM is configured yet. An administrator can set one up under Admin → Integrations → LLM "
                   "(Anthropic, OpenAI, Circuit or any OpenAI-compatible server).")
        return

    left, right = st.columns([1, 3.6], gap="small")  # the conversations panel is 30% wider than the earlier 1:5 split (16.7% -> 21.7% of the width)
    with left:
        _sessions_panel(sessions, sid)
    with right:
        if err := st.session_state.pop("chat_error", None):
            st.error(err)
        lost = st.session_state.pop("chat_lost", None)
        feed = st.container(key="chat_msgs")  # the conversation: the only thing on the page that scrolls
        with feed:
            welcome = st.empty()
            if session and session["messages"]:
                _show(session["messages"], session.get("routes") or {}, me)
            elif not lost:
                with welcome.container():
                    _welcome()
            if lost:
                st.error(f"Your message was not sent: {lost['error']}")
                st.code(lost["text"], language=None)
            if session and session.get("pending"):
                _approval(sid, session["pending"], provider)

        if session and session.get("pending"):
            return
        with st.container(key="chat_input_row"):
            lib, box = st.columns([1.1, 5], vertical_alignment="center")
            with lib.popover("Prompts", icon=":material/lightbulb:", use_container_width=True):
                for group, items in PROMPT_LIBRARY.items():
                    st.markdown(f"**{group}**")
                    for i, text in enumerate(items):
                        st.button(text, key=f"lib_{group}_{i}", on_click=_ask, args=(text,), use_container_width=True)
            typed = box.chat_input("Ask the assistant a question")
        st.markdown('<div class="chat-foot">The assistant can make mistakes. Verify important responses.</div>', unsafe_allow_html=True)
        if prompt := (st.session_state.pop("chat_prompt", None) or typed):
            welcome.empty()
            with feed:  # the message appears in the conversation straight away, with "Thinking..." while the answer is worked out
                with st.chat_message("user", avatar=me):
                    st.markdown(prompt)
                with st.chat_message("assistant", avatar=avatar("AI", NAVY)):
                    with st.spinner("Thinking..."):
                        try:
                            if not sid:
                                sid = api.post("/api/chat/sessions", {"provider": provider})["id"]
                                st.session_state["chat_sid"] = sid
                            _send(sid, spinner=False, message=prompt, provider=provider)
                        except api.ApiError as e:
                            st.session_state["chat_lost"] = {"text": prompt, "error": e.detail}
            st.rerun()
        elif session and session["messages"]:
            _scroll_to_latest(f"{session['id']}:{len(session['messages'])}:{bool(session.get('pending'))}")
