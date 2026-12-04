"""One-click "OAuth sign-in" button that opens the provider's sign-in in a separate popup WINDOW, fresh every time.

The click happens inside this small component, so the browser treats window.open as a real user action (a script
running after a Streamlit rerun would be blocked as an unwanted popup). The popup opens the API's /launch URL, which
authenticates with the app's session cookie, starts a brand-new sign-in (new one-time state and PKCE) and redirects to
the provider. Nothing secret is placed in the page."""
import json
from html import escape
from os import getenv
from urllib.parse import quote

import streamlit.components.v1 as components

TEMPLATE = """
<style>
  html, body { margin: 0; padding: 0; background: transparent; }
  button { font: 600 14px "Helvetica Neue", Helvetica, Arial, sans-serif; padding: .45rem 1rem; color: #1B2733;
           background: #fff; border: 1px solid #D5DCE4; border-radius: 4px; cursor: pointer; }
  button:hover { border-color: #049FD9; color: #049FD9; }
  #msg { font: 13px "Helvetica Neue", Helvetica, Arial, sans-serif; color: #5B6B7B; margin-top: .4rem; }
  a { color: #049FD9; }
</style>
<button id="go" type="button">__LABEL__</button>
<div id="msg"></div>
<script>
  const BASE = __BASE__, PATH = __PATH__;
  document.getElementById("go").addEventListener("click", () => {
    let origin = BASE;
    if (!origin) { try { origin = window.parent.location.origin; } catch (e) { origin = ""; } }
    const url = origin + PATH;
    const w = Math.min(560, screen.availWidth - 40), h = Math.min(760, screen.availHeight - 80);
    const left = Math.max(0, Math.round((screen.availWidth - w) / 2)), top = Math.max(0, Math.round((screen.availHeight - h) / 3));
    const win = window.open(url, "_blank", `popup=yes,width=${w},height=${h},left=${left},top=${top}`);
    const msg = document.getElementById("msg");
    if (win) { win.opener = null; msg.textContent = "Sign-in opened in a new window."; }
    else { msg.innerHTML = 'Your browser blocked the window. Allow pop-ups for this site, or <a target="_blank" rel="noopener" href="' + url + '">open the sign-in page</a>.'; }
  });
</script>
"""


def render(plugin_id: str, label: str = "OAuth sign-in", height: int = 70) -> None:
    path = f"/api/oauth/{quote(plugin_id, safe='')}/launch"
    if getenv("DESKTOP_MODE", "").lower() == "true":
        base = getenv("PUBLIC_API_URL")
        if not base:
            raise RuntimeError("PUBLIC_API_URL is required for desktop OAuth sign-in")
    else:
        base = getenv("PUBLIC_URL", "")
    html = (TEMPLATE.replace("__LABEL__", escape(label)).replace("__BASE__", json.dumps(base.rstrip("/")))
            .replace("__PATH__", json.dumps(path)))
    components.html(html, height=height)
