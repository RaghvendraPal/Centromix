"""OAuth authorization-code + PKCE flow, driven end to end against an in-process fake token endpoint."""
import base64
import hashlib
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

PW = "correct-horse-battery"


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


class FakeTokenServer:
    """Stands in for the provider's token endpoint and checks the PKCE verifier like a real one would."""

    def __init__(self):
        self.requests: list[dict] = []
        self.challenge: str | None = None
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                outer.requests.append(form)
                if form.get("grant_type") == "authorization_code":
                    digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
                    ok = form.get("code") == "the-code" and digest == outer.challenge
                    body = {"access_token": "at-1", "refresh_token": "rt-1", "expires_in": 3600} if ok else {"error": "bad"}
                elif form.get("grant_type") == "refresh_token" and form.get("refresh_token") == "rt-1":
                    body = {"access_token": "at-2", "refresh_token": "rt-2", "expires_in": 3600}
                else:
                    body = {"error": "bad"}
                data = json.dumps(body).encode()
                self.send_response(200 if "error" not in body else 400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/token"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(scope="module")
def idp():
    s = FakeTokenServer()
    yield s
    s.stop()


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


def make_plugin(client, admin, idp, pid, client_id):
    r = client.post("/api/plugins", headers=admin, json={
        "id": pid, "name": "OAuth Test", "enabled": False, "secrets": {"CLIENT_SECRET": "cs-xyz"},
        "config": {"transport": "streamable_http", "url": "http://127.0.0.1:9/x",
                   "headers": {"Authorization": "Bearer ${ACCESS_TOKEN}"},
                   "auth": {"type": "oauth2", "authorize_url": "https://idp.example/authorize", "token_url": idp.url,
                            "client_id": client_id, "scopes": ["spark:messages_read", "spark:rooms_read"]}}})
    assert r.status_code == 201, r.text


def test_missing_client_id_gives_actionable_instructions(client, admin, idp):
    make_plugin(client, admin, idp, "oauthempty", client_id="")
    try:
        r = client.get("/api/oauth/oauthempty/start", headers=admin)
        assert r.status_code == 422
        msg = r.json()["detail"]
        assert "Client ID" in msg and "Save changes" in msg and "/api/oauth/callback" in msg
    finally:
        client.delete("/api/plugins/oauthempty", headers=admin)


def test_full_flow_pkce_state_tokens_and_refresh(client, admin, idp, caplog):
    caplog.set_level(logging.DEBUG)
    from app.core import secret_store
    make_plugin(client, admin, idp, "oauthtest", client_id="cid-123")
    try:
        # 1. start: a correct authorization URL
        url = client.get("/api/oauth/oauthtest/start", headers=admin).json()["url"]
        u, q = urlparse(url), parse_qs(urlparse(url).query)
        assert f"{u.scheme}://{u.netloc}{u.path}" == "https://idp.example/authorize"
        assert q["client_id"] == ["cid-123"] and q["response_type"] == ["code"]
        assert q["redirect_uri"][0].endswith("/api/oauth/callback")
        assert q["scope"] == ["spark:messages_read spark:rooms_read"]
        assert q["code_challenge_method"] == ["S256"] and q["code_challenge"][0] and q["state"][0]
        idp.challenge, state = q["code_challenge"][0], q["state"][0]
        # the browser is only ever given public values: never the client secret or a token
        assert "client_secret" not in q and "cs-xyz" not in url and "secret" not in url.lower()

        # 2. callback (public, browser redirect): exchanges the code with the matching PKCE verifier
        r = client.get("/api/oauth/callback", params={"code": "the-code", "state": state}, follow_redirects=False)
        assert r.status_code == 307 and "oauth=ok" in r.headers["location"] and "plugin=oauthtest" in r.headers["location"]
        form = idp.requests[-1]
        assert form["client_id"] == "cid-123" and form["client_secret"] == "cs-xyz"  # secret came from the credential store
        assert form["redirect_uri"] == q["redirect_uri"][0]
        stored = secret_store.get("plugin/oauthtest")
        assert stored["ACCESS_TOKEN"] == "at-1" and stored["REFRESH_TOKEN"] == "rt-1" and stored["CLIENT_SECRET"] == "cs-xyz"
        info = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "oauthtest")
        assert {"ACCESS_TOKEN", "REFRESH_TOKEN", "EXPIRES_AT"} <= set(info["secret_names"])
        assert "at-1" not in str(info) and "cs-xyz" not in str(info)  # names only, never values

        # 3. the state is single-use
        again = client.get("/api/oauth/callback", params={"code": "the-code", "state": state}, follow_redirects=False)
        assert again.status_code == 400 and "state" in again.json()["detail"]

        # 4. an access token that is about to expire is refreshed when the plugin (re)connects
        stored["EXPIRES_AT"] = "1"
        secret_store.put("plugin/oauthtest", stored)
        assert client.post("/api/plugins/oauthtest/reconnect", headers=admin).status_code == 200
        assert idp.requests[-1]["grant_type"] == "refresh_token"
        assert secret_store.get("plugin/oauthtest")["ACCESS_TOKEN"] == "at-2"
        # nothing secret was written to the logs during the whole flow
        # (the one-time authorization `code` is not listed: it is in the callback URL by design, is single-use and short-lived,
        #  and is useless without the PKCE verifier. Access logs of any HTTP server record URLs.)
        for value in ("cs-xyz", "at-1", "rt-1", "at-2", "rt-2"):
            assert value not in caplog.text, f"{value!r} appeared in the logs"
    finally:
        client.delete("/api/plugins/oauthtest", headers=admin)


def test_provider_error_redirects_back_with_a_flag(client):
    r = client.get("/api/oauth/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"].endswith("/?oauth=error")


def test_unknown_state_is_rejected(client):
    r = client.get("/api/oauth/callback", params={"code": "x", "state": "never-issued"}, follow_redirects=False)
    assert r.status_code == 400


def test_only_admins_can_start_oauth(client, admin):
    client.put("/api/settings", headers=admin, json={"values": {"allow_registration": True}})
    u = client.post("/api/auth/register", json={"email": "oauthuser@example.com", "password": PW}).json()
    client.delete("/api/settings/allow_registration", headers=admin)
    assert client.get("/api/oauth/webex/start", headers=hdr(u["access_token"])).status_code == 403
    assert client.get("/api/oauth/webex/start").status_code == 401


def test_oauth_urls_must_be_https_except_loopback(client, admin, idp):
    """The token endpoint receives the client secret, so it may not be plain http (or link-local)."""
    def create(**auth):
        base = {"type": "oauth2", "authorize_url": "https://idp.example/authorize", "token_url": "https://idp.example/token",
                "client_id": "c", "scopes": []}
        return client.post("/api/plugins", headers=admin, json={"id": "httpscheck", "name": "x", "enabled": False,
                           "config": {"url": "http://127.0.0.1:9/x", "auth": {**base, **auth}}})
    try:
        for bad in ("http://idp.example/token", "http://10.0.0.5/token", "ftp://idp.example/token",
                    "https://169.254.169.254/token", ""):
            if bad:
                r = create(token_url=bad)
                assert r.status_code == 422 and "OAuth token url" in r.json()["detail"], (bad, r.text)
        assert create(authorize_url="http://idp.example/authorize").status_code == 422
        assert create().status_code == 201  # https everywhere: fine
        client.delete("/api/plugins/httpscheck", headers=admin)
        assert create(token_url=idp.url).status_code == 201  # http on loopback: local development only
    finally:
        client.delete("/api/plugins/httpscheck", headers=admin)


def test_provider_rejection_reports_a_safe_reason_for_the_right_plugin(client, admin, idp, caplog):
    caplog.set_level(logging.WARNING)
    make_plugin(client, admin, idp, "oautherr", client_id="cid-1")
    try:
        state = parse_qs(urlparse(client.get("/api/oauth/oautherr/start", headers=admin).json()["url"]).query)["state"][0]
        r = client.get("/api/oauth/callback", follow_redirects=False, params={
            "error": "invalid_scope", "error_description": "The requested scope is invalid.", "state": state})
        loc = r.headers["location"]
        q = parse_qs(urlparse(loc).query)
        assert r.status_code == 307 and q["oauth"] == ["error"] and q["plugin"] == ["oautherr"] and q["reason"] == ["invalid_scope"]
        assert "requested+scope" not in loc and "requested%20scope" not in loc  # provider free text is never forwarded
        assert "invalid_scope" in caplog.text and "oautherr" in caplog.text  # but it is logged for the operator
        # the state is consumed: the same rejection cannot be replayed
        again = parse_qs(urlparse(client.get("/api/oauth/callback", follow_redirects=False,
                         params={"error": "invalid_scope", "state": state}).headers["location"]).query)
        assert again == {"oauth": ["error"]}
    finally:
        client.delete("/api/plugins/oautherr", headers=admin)


def test_crafted_error_links_cannot_inject_text_into_the_ui(client):
    evil = "[click here](https://evil.example) <script>alert(1)</script>"
    r = client.get("/api/oauth/callback", follow_redirects=False,
                   params={"error": evil, "error_description": evil, "state": "not-issued-by-us"})
    assert r.headers["location"].endswith("/?oauth=error")  # no plugin, no reason, nothing reflected


def test_unknown_error_codes_are_not_passed_on_even_with_a_valid_state(client, admin, idp):
    make_plugin(client, admin, idp, "oautherr2", client_id="cid-1")
    try:
        state = parse_qs(urlparse(client.get("/api/oauth/oautherr2/start", headers=admin).json()["url"]).query)["state"][0]
        loc = client.get("/api/oauth/callback", follow_redirects=False,
                         params={"error": "<b>weird</b>", "state": state}).headers["location"]
        assert parse_qs(urlparse(loc).query) == {"oauth": ["error"], "plugin": ["oautherr2"]}  # no reason
    finally:
        client.delete("/api/plugins/oautherr2", headers=admin)


def test_mcp_url_cannot_be_the_oauth_authorize_or_token_url(client, admin, idp):
    """The mistake that left Webex's MCP URL pointing at its sign-in page."""
    for field in ("authorize_url", "token_url"):
        auth = {"type": "oauth2", "authorize_url": "https://webexapis.com/v1/authorize",
                "token_url": "https://webexapis.com/v1/access_token", "client_id": "c", "scopes": []}
        r = client.post("/api/plugins", headers=admin, json={"id": "urlmix", "name": "x", "enabled": False,
                        "config": {"url": auth[field] + "/", "auth": auth}})
        assert r.status_code == 422 and "MCP server URL" in r.json()["detail"], (field, r.text)
    client.delete("/api/plugins/urlmix", headers=admin)


# ---- the sign-in popup: /launch ---------------------------------------------------------------------
def _session_cookie(client, email=None, password=PW):
    r = client.post("/api/auth/login", json={"email": email or "admin@example.com", "password": password})
    return {"Cookie": f"hub_rt={r.json()['refresh_token']}"}, r.json()


def test_launch_starts_a_fresh_signin_every_time_and_each_is_valid_once(client, admin, idp):
    make_plugin(client, admin, idp, "oauthlaunch", client_id="cid-9")
    try:
        cookie, _ = _session_cookie(client)
        states = []
        for _ in range(3):  # three clicks = three independent sign-ins
            r = client.get("/api/oauth/oauthlaunch/launch", headers=cookie, follow_redirects=False)
            assert r.status_code == 302 and r.headers["cache-control"] == "no-store"
            loc = urlparse(r.headers["location"])
            q = parse_qs(loc.query)
            assert f"{loc.scheme}://{loc.netloc}{loc.path}" == "https://idp.example/authorize" and q["client_id"] == ["cid-9"]
            states.append((q["state"][0], q["code_challenge"][0]))
        assert len({s for s, _ in states}) == 3 and len({c for _, c in states}) == 3  # new state and PKCE each time
        # every state works exactly once (a failed attempt never poisons the next click)
        for st_, _ in states[:2]:
            first = client.get("/api/oauth/callback", params={"error": "access_denied", "state": st_}, follow_redirects=False)
            assert "plugin=oauthlaunch" in first.headers["location"]
            replay = client.get("/api/oauth/callback", params={"error": "access_denied", "state": st_}, follow_redirects=False)
            assert "plugin=" not in replay.headers["location"]
    finally:
        client.delete("/api/plugins/oauthlaunch", headers=admin)


def test_launch_refuses_anyone_without_an_admin_session(client, admin, idp):
    make_plugin(client, admin, idp, "oauthlaunch2", client_id="cid-9")
    try:
        for headers, code in [({}, 401), ({"Cookie": "hub_rt=garbage"}, 401)]:
            r = client.get("/api/oauth/oauthlaunch2/launch", headers=headers, follow_redirects=False)
            assert r.status_code == code and "sign in to the app again" in r.text and "location" not in r.headers
        # a signed-in non-admin
        client.put("/api/settings", headers=admin, json={"values": {"allow_registration": True}})
        client.post("/api/auth/register", json={"email": "launchuser@example.com", "password": PW})
        client.delete("/api/settings/allow_registration", headers=admin)
        user_cookie, _ = _session_cookie(client, "launchuser@example.com")
        r = client.get("/api/oauth/oauthlaunch2/launch", headers=user_cookie, follow_redirects=False)
        assert r.status_code == 403 and "Only administrators" in r.text
        # a revoked session (signed out) no longer works
        cookie, tokens = _session_cookie(client)
        client.post("/api/auth/logout", json={"refresh_token": tokens["refresh_token"]})
        assert client.get("/api/oauth/oauthlaunch2/launch", headers=cookie, follow_redirects=False).status_code == 401
    finally:
        client.delete("/api/plugins/oauthlaunch2", headers=admin)


def test_launch_cannot_be_triggered_from_another_site(client, admin, idp):
    make_plugin(client, admin, idp, "oauthlaunch3", client_id="cid-9")
    try:
        cookie, _ = _session_cookie(client)
        r = client.get("/api/oauth/oauthlaunch3/launch", headers={**cookie, "Sec-Fetch-Site": "cross-site"}, follow_redirects=False)
        assert r.status_code == 403 and "location" not in r.headers
        for ok in ("same-origin", "same-site", "none"):  # none = typed or opened by the user
            r = client.get("/api/oauth/oauthlaunch3/launch", headers={**cookie, "Sec-Fetch-Site": ok}, follow_redirects=False)
            assert r.status_code == 302, ok
    finally:
        client.delete("/api/plugins/oauthlaunch3", headers=admin)


def test_launch_explains_setup_problems_in_the_window_and_escapes_text(client, admin, idp):
    make_plugin(client, admin, idp, "oauthlaunch4", client_id="")
    try:
        cookie, _ = _session_cookie(client)
        r = client.get("/api/oauth/oauthlaunch4/launch", headers=cookie, follow_redirects=False)
        assert r.status_code == 422 and "Client ID" in r.text and "Save changes" in r.text
        r = client.get("/api/oauth/no-such-plugin/launch", headers=cookie, follow_redirects=False)
        assert r.status_code == 404 and "<script" not in r.text
        evil = client.get("/api/oauth/%3Cscript%3Ealert(1)%3C%2Fscript%3E/launch", headers=cookie, follow_redirects=False)
        assert "<script>alert(1)</script>" not in evil.text
    finally:
        client.delete("/api/plugins/oauthlaunch4", headers=admin)


# ---- flaky networks: the token exchange retries only when nothing was sent ---------------------------
def _signin_until_callback(client, admin, idp, pid):
    make_plugin(client, admin, idp, pid, client_id="cid-r")
    q = parse_qs(urlparse(client.get(f"/api/oauth/{pid}/start", headers=admin).json()["url"]).query)
    idp.challenge = q["code_challenge"][0]
    return q["state"][0]


def _flaky_post(monkeypatch, failures, error):
    import httpx
    calls = {"n": 0}
    real = httpx.AsyncClient.post

    async def post(self, *a, **kw):
        calls["n"] += 1
        if calls["n"] <= failures:
            raise error("simulated network drop")
        return await real(self, *a, **kw)

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    return calls


def test_dropped_connections_are_retried_and_the_code_is_not_wasted(client, admin, idp, monkeypatch):
    import httpx
    from app.core import secret_store
    state = _signin_until_callback(client, admin, idp, "oauthflaky")
    try:
        calls = _flaky_post(monkeypatch, 2, httpx.ConnectError)  # two handshakes dropped, the third works
        r = client.get("/api/oauth/callback", params={"code": "the-code", "state": state}, follow_redirects=False)
        assert r.status_code == 307 and "oauth=ok" in r.headers["location"] and calls["n"] == 3
        assert secret_store.get("plugin/oauthflaky")["ACCESS_TOKEN"] == "at-1"
    finally:
        client.delete("/api/plugins/oauthflaky", headers=admin)


def test_gives_up_with_a_clear_message_after_three_connection_failures(client, admin, idp, monkeypatch):
    import httpx
    state = _signin_until_callback(client, admin, idp, "oauthdown")
    try:
        calls = _flaky_post(monkeypatch, 99, httpx.ConnectError)
        r = client.get("/api/oauth/callback", params={"code": "the-code", "state": state}, follow_redirects=False)
        assert r.status_code == 502 and "after 3 tries" in r.json()["detail"] and calls["n"] == 3
    finally:
        client.delete("/api/plugins/oauthdown", headers=admin)


def test_a_failure_after_the_request_may_have_been_sent_is_not_retried(client, admin, idp, monkeypatch):
    """A read error could mean the provider already used the one-time code: retrying would only fail with invalid_grant."""
    import httpx
    state = _signin_until_callback(client, admin, idp, "oauthread")
    try:
        calls = _flaky_post(monkeypatch, 99, httpx.ReadError)
        r = client.get("/api/oauth/callback", params={"code": "the-code", "state": state}, follow_redirects=False)
        assert r.status_code == 502 and "start the sign-in again" in r.json()["detail"] and calls["n"] == 1
    finally:
        client.delete("/api/plugins/oauthread", headers=admin)
