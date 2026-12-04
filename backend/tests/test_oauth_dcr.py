"""Dynamic client registration (RFC 7591): no Client ID has to be typed in, the app registers itself once."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

PW = "correct-horse-battery"


class FakeRegistry:
    def __init__(self):
        self.bodies: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                data = json.dumps({"client_id": f"dcr-client-{len(outer.bodies)}"}).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/register"


@pytest.fixture(scope="module")
def reg():
    r = FakeRegistry()
    yield r
    r.server.shutdown()
    r.server.server_close()


def test_registers_once_then_reuses_the_client_id(client, reg):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    admin = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = client.post("/api/plugins", headers=admin, json={
        "id": "dcrtest", "name": "DCR Test", "enabled": False,
        "config": {"transport": "streamable_http", "url": "http://127.0.0.1:9/x",
                   "headers": {"Authorization": "Bearer ${ACCESS_TOKEN}"},
                   "auth": {"type": "oauth2", "authorize_url": "https://idp.example/authorize",
                            "token_url": "https://idp.example/token", "registration_url": reg.url,
                            "client_id": "", "scopes": ["read:me"]}}})
    assert r.status_code == 201, r.text
    try:
        first = client.get("/api/oauth/dcrtest/start", headers=admin)
        assert first.status_code == 200, first.text
        q = parse_qs(urlparse(first.json()["url"]).query)
        assert q["client_id"] == ["dcr-client-1"] and q["resource"] == ["http://127.0.0.1:9/x"] and q["prompt"] == ["consent"]  # RFC 8707
        body = reg.bodies[0]
        assert body["token_endpoint_auth_method"] == "none" and body["redirect_uris"][0].endswith("/api/oauth/callback")
        # second sign-in reuses the saved client id (and it is persisted on the plugin)
        q = parse_qs(urlparse(client.get("/api/oauth/dcrtest/start", headers=admin).json()["url"]).query)
        assert q["client_id"] == ["dcr-client-1"] and len(reg.bodies) == 1
        saved = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "dcrtest")
        assert saved["config"]["auth"]["client_id"] == "dcr-client-1"
    finally:
        client.delete("/api/plugins/dcrtest", headers=admin)


def test_malformed_scopes_are_rejected_with_a_clear_message(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    admin = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = client.post("/api/plugins", headers=admin, json={
        "id": "badscope", "name": "Bad", "enabled": False,
        "config": {"transport": "streamable_http", "url": "http://127.0.0.1:9/x",
                   "auth": {"type": "oauth2", "authorize_url": "https://idp.example/a", "token_url": "https://idp.example/t",
                            "scopes": ["(read:me", "offline_access"]}}})
    assert r.status_code == 422 and "(read:me" in r.json()["detail"] and "not a valid OAuth scope" in r.json()["detail"]


def test_every_catalog_template_is_valid_and_the_webex_ones_use_oauth_with_their_servers_scopes():
    from app.core.registry import load_catalog, validate_config
    catalog = {c["id"]: c for c in load_catalog()}
    for entry in catalog.values():
        c = entry["config"]
        if not (c.get("command") or c.get("url")):
            continue  # a template that leaves the address for the user to fill in is checked when they save it
        validate_config(c, trusted=c.get("transport") == "stdio")  # no template may be rejected when it is added (stdio ones need the admin setting)
    meet = catalog["webex_meetings"]["config"]
    assert meet["url"] == "https://mcp.webexapis.com/mcp/webex-meeting" and meet["headers"] == {"Authorization": "Bearer ${ACCESS_TOKEN}"}
    assert meet["auth"]["type"] == "oauth2" and meet["auth"]["token_url"] == "https://webexapis.com/v1/access_token"
    assert set(meet["auth"]["scopes"]) == {"spark:mcp", "meeting:schedules_read", "meeting:schedules_write", "meeting:participants_read",
                                           "meeting:summaries_read", "meeting:recordings_read", "meeting:transcripts_read"}  # what the server requires
    msg = catalog["webex"]["config"]["auth"]
    assert msg["authorize_url"] == meet["auth"]["authorize_url"] and msg["token_url"] == meet["auth"]["token_url"]  # the same Webex Integration works for both
    assert "spark:mcp" in msg["scopes"] and not any(s.startswith("meeting:") for s in msg["scopes"])  # the messaging token has no meeting permissions
    assert catalog["webex_meetings"]["secrets"] == ["CLIENT_SECRET"]
