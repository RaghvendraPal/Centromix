"""Shows the result of an OAuth sign-in after the provider sends the browser back to the app (?oauth=...).

The backend only passes an allow-listed OAuth error code (never the provider's free text), and the wording shown here
is ours, so nothing attacker-controlled is displayed."""
import streamlit as st

from core import api_client as api

GUIDE = {
    "invalid_scope": ("{name} rejected the scopes this app asked for (invalid_scope). Every requested scope must be "
                      "enabled on your OAuth app at the provider. Requested: {scopes}. Either enable them in the "
                      "provider's developer portal, or change the list in Integrations > {name} > OAuth app > Scopes."),
    "access_denied": "Sign-in to {name} was cancelled or denied at the provider.",
    "unauthorized_client": ("{name} says this client is not allowed to use this sign-in flow. Check the Client ID and "
                            "that the app was created as the right kind of OAuth app."),
    "invalid_request": ("{name} rejected the request. Check the Client ID, and that the redirect URI registered with the "
                        "provider is exactly the one shown under Integrations > {name} > OAuth app."),
    "server_error": "{name}'s sign-in service had a problem. Try again in a moment.",
    "temporarily_unavailable": "{name}'s sign-in service is temporarily unavailable. Try again in a moment.",
}
GENERIC = "Sign-in to {name} failed. The provider did not say why; check the Client ID, secret, scopes and redirect URI."


def capture() -> None:
    """Read ?oauth=ok|error[&plugin=..&reason=..] once, remember it, and clean the URL."""
    status = st.query_params.get("oauth")
    if not status:
        return
    st.session_state["oauth_notice"] = {"status": status, "plugin": st.query_params.get("plugin", ""),
                                        "reason": st.query_params.get("reason", "")}
    st.query_params.clear()


def render() -> None:
    n = st.session_state.get("oauth_notice")
    if not n:
        return
    plugin, scopes = None, "(only admins can see the list)"
    if n["plugin"]:
        try:
            plugin = next((p for p in api.get("/api/plugins") if p["id"] == n["plugin"]), None)
        except api.ApiError:
            plugin = None
    name = plugin["name"] if plugin else (n["plugin"] or "the integration")
    if plugin and plugin.get("config"):
        scopes = " ".join(f"`{s}`" for s in (plugin["config"].get("auth") or {}).get("scopes", [])) or "(none)"
    if n["status"] == "ok":
        st.success(f"Signed in to {name}. The integration is connecting. If this page opened in a separate sign-in window, you can close that window.")
    else:
        st.error(GUIDE.get(n["reason"], GENERIC).format(name=name, scopes=scopes))
    if st.button("Dismiss", key="oauth_dismiss"):
        st.session_state.pop("oauth_notice", None)
        st.rerun()
