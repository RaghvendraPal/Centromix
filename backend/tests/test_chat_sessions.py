"""Saved chat sessions, the provider picker and the Circuit provider, against an in-process fake LLM service."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

PW = "correct-horse-battery"


class FakeLLM:
    """OpenAI-style completions at /v1/..., plus Circuit's token endpoint and deployment URL scheme."""

    def __init__(self):
        self.calls: list[dict] = []
        self.tokens_issued = 0
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, obj):
                data = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers["Content-Length"])).decode()
                u = urlparse(self.path)
                if u.path == "/token":
                    outer.tokens_issued += 1
                    outer.calls.append({"kind": "token", "auth": self.headers.get("Authorization"), "form": raw})
                    return self.reply(200, {"access_token": f"tok-{outer.tokens_issued}", "expires_in": 3600})
                body = json.loads(raw)
                last = body["messages"][-1]["content"]
                outer.calls.append({"kind": "chat", "path": u.path, "query": parse_qs(u.query), "api_key": self.headers.get("api-key"),
                                    "bearer": self.headers.get("Authorization"), "body": body})
                if "FAIL" in str(last):
                    return self.reply(500, {"error": "boom"})
                self.reply(200, {"choices": [{"message": {"role": "assistant", "content": f"echo: {last}"}}]})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"


@pytest.fixture(scope="module")
def llm_server():
    f = FakeLLM()
    yield f
    f.server.shutdown()
    f.server.server_close()


def login(client, email):
    r = client.post("/api/auth/login", json={"email": email, "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": email, "password": PW})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def admin(client, llm_server):
    h = login(client, "admin@example.com")
    client.put("/api/llm", headers=h, json={"provider": "custom", "values": {"base_url": llm_server.base + "/v1", "model": "m1"}})
    client.put("/api/llm", headers=h, json={"provider": "circuit", "values": {
        "client_id": "cid", "client_secret": "csec", "app_key": "app-1", "model": "dep-a",
        "base_url": llm_server.base + "/deployments", "token_url": llm_server.base + "/token"}})
    client.put("/api/llm", headers=h, json={"provider": "custom", "values": {}})  # custom stays the default
    yield h
    for key in ("llm_provider", *(f"llm.{p}.{f}" for p, fs in (("custom", ("base_url", "model")), ("circuit", (
            "client_id", "client_secret", "app_key", "model", "base_url", "token_url"))) for f in fs)):
        client.delete(f"/api/settings/{key}", headers=h)


@pytest.fixture(scope="module")
def bob(client, admin):
    client.post("/api/users", headers=admin, json={"email": "chatbob@example.com", "password": PW})
    return login(client, "chatbob@example.com")


def test_only_configured_providers_can_be_picked_default_first(client, admin):
    got = client.get("/api/chat/providers", headers=admin).json()
    assert [p["id"] for p in got] == ["custom", "circuit"] and got[0]["active"] is True  # openai/anthropic have no key
    assert client.get("/api/chat/providers").status_code == 401


def test_a_session_keeps_its_history_and_is_titled_from_the_first_message(client, admin):
    s = client.post("/api/chat/sessions", headers=admin, json={}).json()
    assert s["title"] == "New chat" and s["messages"] == []
    r = client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "hello there"})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["title"] == "hello there" and got["messages"][-1]["content"][0]["text"] == "echo: hello there"
    client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "and again"})
    reopened = client.get(f"/api/chat/sessions/{s['id']}", headers=admin).json()
    assert [m["role"] for m in reopened["messages"]] == ["user", "assistant", "user", "assistant"]
    assert reopened["title"] == "hello there"  # only the first message names it
    assert s["id"] in [x["id"] for x in client.get("/api/chat/sessions", headers=admin).json()]


def test_the_provider_chosen_for_a_session_is_used_and_remembered(client, admin, llm_server):
    s = client.post("/api/chat/sessions", headers=admin, json={"provider": "circuit"}).json()
    n = len(llm_server.calls)
    r = client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "via circuit"})
    assert r.status_code == 200, r.text
    token_call, chat_call = llm_server.calls[n], llm_server.calls[n + 1]
    assert token_call["kind"] == "token" and token_call["auth"].startswith("Basic ") and "client_credentials" in token_call["form"]
    assert chat_call["path"] == "/deployments/dep-a/chat/completions" and chat_call["query"] == {"api-version": ["2025-04-01-preview"]}
    assert chat_call["api_key"] == "tok-1" and chat_call["bearer"] is None
    assert json.loads(chat_call["body"]["user"]) == {"appkey": "app-1"}
    assert r.json()["provider"] == "circuit"
    # the token is reused, and switching provider mid-session works
    client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "again"})
    assert llm_server.tokens_issued == 1
    r = client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "now custom", "provider": "custom"})
    assert r.json()["provider"] == "custom" and llm_server.calls[-1]["path"] == "/v1/chat/completions"


def test_a_failed_model_call_saves_nothing_and_explains(client, admin):
    s = client.post("/api/chat/sessions", headers=admin, json={}).json()
    r = client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "FAIL please"})
    assert r.status_code == 502 and "500" in r.json()["detail"]
    after = client.get(f"/api/chat/sessions/{s['id']}", headers=admin).json()
    assert after["messages"] == [] and after["title"] == "New chat"


def test_rename_delete_and_unknown_provider(client, admin):
    s = client.post("/api/chat/sessions", headers=admin, json={}).json()
    assert client.patch(f"/api/chat/sessions/{s['id']}", headers=admin, json={"title": "Release notes"}).json()["title"] == "Release notes"
    assert client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "x", "provider": "nope"}).status_code == 422
    assert client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={}).status_code == 422
    assert client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"approve": True}).status_code == 422  # nothing pending
    assert client.delete(f"/api/chat/sessions/{s['id']}", headers=admin).status_code == 204
    assert client.get(f"/api/chat/sessions/{s['id']}", headers=admin).status_code == 404


def test_users_cannot_see_or_touch_each_others_sessions(client, admin, bob):
    mine = client.post("/api/chat/sessions", headers=admin, json={}).json()
    client.post(f"/api/chat/sessions/{mine['id']}/send", headers=admin, json={"message": "private"})
    assert mine["id"] not in [x["id"] for x in client.get("/api/chat/sessions", headers=bob).json()]
    for call in (lambda: client.get(f"/api/chat/sessions/{mine['id']}", headers=bob),
                 lambda: client.patch(f"/api/chat/sessions/{mine['id']}", headers=bob, json={"title": "x"}),
                 lambda: client.delete(f"/api/chat/sessions/{mine['id']}", headers=bob),
                 lambda: client.post(f"/api/chat/sessions/{mine['id']}/send", headers=bob, json={"message": "hi"})):
        assert call().status_code == 404
    assert client.get(f"/api/chat/sessions/{mine['id']}", headers=admin).status_code == 200


def test_circuit_credentials_are_never_returned(client, admin):
    text = client.get("/api/llm", headers=admin).text
    assert "csec" not in text and "app-1" not in text
    circuit = next(p for p in client.get("/api/llm", headers=admin).json()["providers"] if p["id"] == "circuit")
    assert set(circuit["secrets_set"]) == {"client_secret", "app_key"}


# ---- voice: a spoken question gets a short, speakable answer -------------------------------------------------------------
def test_a_spoken_message_asks_for_a_short_plain_answer(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from app.core import agent, llm

    seen = []

    async def fake_step(messages, tools, system, max_tokens=2000, **kw):
        seen.append(system)
        return [{"type": "text", "text": "ok"}]

    monkeypatch.setattr(llm, "step", fake_step)
    mgr = SimpleNamespace(is_ready=lambda i: True, tools=lambda i: [])
    reg = SimpleNamespace(list_all=lambda: [])
    asyncio.run(agent.chat([{"role": "user", "content": "hi"}], mgr, reg, voice=True))
    spoken = list(seen)
    seen.clear()
    asyncio.run(agent.chat([{"role": "user", "content": "hi"}], mgr, reg))
    assert agent.VOICE_STYLE.strip().startswith("The user is speaking") and "at most three short sentences" in agent.VOICE_STYLE
    assert any(sys_.endswith(agent.VOICE_STYLE) for sys_ in spoken)  # the model that answers is told to keep it short and plain
    assert not any(agent.VOICE_STYLE in sys_ for sys_ in seen)  # a typed message gets the normal style


def test_what_remi_says_is_saved_in_the_chat_but_the_model_never_reads_it(client, admin, llm_server):
    s = client.post("/api/chat/sessions", headers=admin, json={}).json()
    r = client.post(f"/api/chat/sessions/{s['id']}/note", headers=admin, json={"text": "Hi Mahesh, how can I help you?"})
    assert r.status_code == 201
    got = client.post(f"/api/chat/sessions/{s['id']}/send", headers=admin, json={"message": "what is on my plate"}).json()
    texts = [m["content"][0]["text"] for m in got["messages"] if m["role"] == "assistant"]
    assert texts[0] == "Hi Mahesh, how can I help you?" and len(got["messages"]) == 3  # greeting, question, answer: all in the chat
    assert got["title"] == "what is on my plate"
    model_saw = json.dumps(llm_server.calls)
    assert "how can I help you" not in model_saw  # the model got only the real conversation
    assert client.post(f"/api/chat/sessions/{s['id']}/note", headers=admin, json={"text": ""}).status_code == 422
