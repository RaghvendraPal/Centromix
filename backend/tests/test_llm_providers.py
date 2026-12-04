"""LLM providers: configured from the UI, stored per provider, translated to/from each provider's API."""
import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.llm_providers.openai_provider import to_openai_messages, to_openai_tools

PW = "correct-horse-battery"


class FakeOpenAI:
    """An OpenAI-style /chat/completions server. Answers 'ok', or calls a tool when the prompt asks for it."""

    def __init__(self):
        self.requests: list[dict] = []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"),
                                       "x": self.headers.get("X-Team"), "body": body})
                wants_tool = any("use the tool" in str(m.get("content")) for m in body["messages"]) and not any(
                    m["role"] == "tool" for m in body["messages"])
                msg = ({"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
                    "name": "webex__search", "arguments": json.dumps({"q": "x"})}}]} if wants_tool
                       else {"role": "assistant", "content": "ok"})
                bad = body["model"] == "bad-model"
                data = b'{"error":"model not found"}' if bad else json.dumps({"choices": [{"message": msg}]}).encode()
                self.send_response(404 if bad else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"


@pytest.fixture(scope="module")
def fake():
    f = FakeOpenAI()
    yield f
    f.server.shutdown()
    f.server.server_close()


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    yield h
    for key in ("llm_provider", *(f"llm.{p}.{f}" for p in ("custom", "openai") for f in ("base_url", "model", "api_key", "headers"))):
        client.delete(f"/api/settings/{key}", headers=h)  # leave no LLM configuration behind for other tests


def test_providers_are_listed_with_the_fields_the_ui_builds_its_form_from(client, admin):
    r = client.get("/api/llm", headers=admin).json()
    ids = {p["id"]: p for p in r["providers"]}
    assert {"anthropic", "openai", "custom"} <= set(ids)
    assert any(f["name"] == "base_url" and f["required"] for f in ids["custom"]["fields"])
    assert any(f["name"] == "ca_cert" for f in ids["custom"]["common_fields"])  # companies that inspect TLS need this


def test_custom_provider_saves_tests_and_never_returns_the_key(client, admin, fake):
    body = {"provider": "custom", "values": {"base_url": fake.url, "model": "llama", "api_key": "sk-secret-1",
                                             "headers": json.dumps({"X-Team": "t1"})}}
    t = client.post("/api/llm/test", headers=admin, json=body)
    assert t.status_code == 200 and t.json()["reply"] == "ok", t.text
    sent = fake.requests[-1]
    assert sent["path"] == "/v1/chat/completions" and sent["auth"] == "Bearer sk-secret-1" and sent["x"] == "t1"
    assert sent["body"]["model"] == "llama" and sent["body"]["messages"][0]["role"] == "system"
    saved = client.put("/api/llm", headers=admin, json=body)
    assert saved.status_code == 200 and saved.json()["active"] == "custom"
    assert "sk-secret-1" not in saved.text and "sk-secret-1" not in client.get("/api/llm", headers=admin).text
    custom = next(p for p in saved.json()["providers"] if p["id"] == "custom")
    assert custom["secrets_set"] == ["api_key"] and custom["values"]["model"] == "llama"
    # a blank key keeps the saved one
    t = client.post("/api/llm/test", headers=admin, json={"provider": "custom", "values": {"api_key": ""}})
    assert t.status_code == 200 and fake.requests[-1]["auth"] == "Bearer sk-secret-1"


def test_settings_are_kept_per_provider_so_a_key_never_goes_to_another_provider(client, admin, fake):
    client.put("/api/llm", headers=admin, json={"provider": "openai", "values": {"api_key": "sk-openai", "model": "gpt-x", "base_url": fake.url}})
    state = {p["id"]: p for p in client.get("/api/llm", headers=admin).json()["providers"]}
    assert state["openai"]["secrets_set"] == ["api_key"] and state["custom"]["secrets_set"] == ["api_key"]
    client.post("/api/llm/test", headers=admin, json={"provider": "custom", "values": {}})
    assert fake.requests[-1]["auth"] == "Bearer sk-secret-1"  # custom still uses its own key
    client.post("/api/llm/test", headers=admin, json={"provider": "openai", "values": {}})
    assert fake.requests[-1]["auth"] == "Bearer sk-openai" and "max_completion_tokens" in fake.requests[-1]["body"]
    client.put("/api/llm", headers=admin, json={"provider": "custom", "values": {}})  # leave custom active for the next tests


def test_missing_required_fields_and_provider_errors_are_explained(client, admin, fake):
    r = client.post("/api/llm/test", headers=admin, json={"provider": "custom", "values": {"base_url": "", "model": ""}})
    assert r.status_code == 503 and "Base URL" in r.json()["detail"] and "Settings > LLM" in r.json()["detail"]
    r = client.post("/api/llm/test", headers=admin, json={"provider": "custom", "values": {"base_url": fake.url, "model": "bad-model"}})
    assert r.status_code == 502 and "404" in r.json()["detail"]
    assert client.post("/api/llm/test", headers=admin, json={"provider": "nope", "values": {}}).status_code == 422
    assert client.put("/api/llm", headers=admin, json={"provider": "custom", "values": {"bogus": "1"}}).status_code == 422


def test_only_admins_may_configure_the_llm(client, admin):
    assert client.get("/api/llm").status_code == 401


def test_bad_ca_certificate_and_headers_give_clear_errors(client, admin, fake):
    base = {"provider": "custom", "values": {"base_url": fake.url, "model": "m"}}
    r = client.post("/api/llm/test", headers=admin, json={**base, "values": {**base["values"], "ca_cert": "not a certificate"}})
    assert r.status_code == 502 and "CA certificate" in r.json()["detail"]
    r = client.post("/api/llm/test", headers=admin, json={**base, "values": {**base["values"], "headers": "{oops"}})
    assert r.status_code == 502 and "JSON" in r.json()["detail"]


def test_tool_calls_round_trip_through_the_neutral_format(client, admin, fake):
    from app.core import llm
    client.put("/api/llm", headers=admin, json={"provider": "custom", "values": {"base_url": fake.url, "model": "llama"}})
    tools = [{"name": "webex__search", "description": "d", "input_schema": {"type": "object", "properties": {"q": {"type": "string"}}}}]
    blocks = asyncio.run(llm.step([{"role": "user", "content": "please use the tool"}], tools, "sys", 100))
    assert blocks == [{"type": "tool_use", "id": "call_1", "name": "webex__search", "input": {"q": "x"}}]
    assert fake.requests[-1]["body"]["tools"][0]["function"]["parameters"]["properties"]["q"]["type"] == "string"
    history = [{"role": "user", "content": "please use the tool"}, {"role": "assistant", "content": blocks},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "found", "is_error": False}]}]
    again = asyncio.run(llm.step(history, tools, "sys", 100))
    assert again == [{"type": "text", "text": "ok"}]
    sent = fake.requests[-1]["body"]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool"]
    assert sent[2]["tool_calls"][0]["function"]["name"] == "webex__search" and sent[3] == {"role": "tool", "tool_call_id": "call_1", "content": "found"}


def test_translation_helpers():
    msgs = [{"role": "assistant", "content": [{"type": "text", "text": "hi"}, {"type": "tool_use", "id": "a", "name": "n", "input": {"k": 1}}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "a", "content": "boom", "is_error": True}]}]
    out = to_openai_messages(msgs, "")
    assert out[0]["content"] == "hi" and json.loads(out[0]["tool_calls"][0]["function"]["arguments"]) == {"k": 1}
    assert out[1]["content"] == "error: boom"
    assert to_openai_tools([{"name": "n", "input_schema": None}])[0]["function"]["parameters"] == {"type": "object", "properties": {}}


# ---- providers that attach extra data to tool calls (Gemini's thought signature) ---------------------------------------
def test_extra_data_on_a_tool_call_comes_back_to_the_same_provider_and_only_to_it():
    from app.llm_providers.openai_provider import OpenAICompatible

    class Resp:  # what Gemini sends back through an OpenAI-style API
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": None, "extra_state": {"k": 1}, "tool_calls": [
                {"id": "c1", "type": "function", "extra_content": {"google": {"thought_signature": "SIG1"}},
                 "function": {"name": "jira__search", "arguments": "{}", "thought_signature": "SIG2"}}]}}]}

    sent = []

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            sent.append(json)
            return Resp()

    import app.llm_providers.openai_provider as mod
    mod.http_client = lambda cfg: Client()
    p = OpenAICompatible({"base_url": "http://x/v1", "model": "m", "_provider": "circuit"})
    blocks = asyncio.run(p.step([{"role": "user", "content": "go"}], [], "sys", 50))
    call = next(b for b in blocks if b["type"] == "tool_use")
    assert call["extra"] == {"from": "circuit", "tool_call": {"extra_content": {"google": {"thought_signature": "SIG1"}}},
                             "function": {"thought_signature": "SIG2"}}
    assert {"type": "provider_state", "from": "circuit", "data": {"extra_state": {"k": 1}}} in blocks
    history = [{"role": "user", "content": "go"}, {"role": "assistant", "content": blocks},
               {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "found", "is_error": False}]}]
    same = to_openai_messages(history, "sys", "circuit")
    tc = same[2]["tool_calls"][0]
    assert tc["extra_content"] == {"google": {"thought_signature": "SIG1"}} and tc["function"]["thought_signature"] == "SIG2"
    assert same[2]["extra_state"] == {"k": 1}  # message level data too
    other = to_openai_messages(history, "sys", "openai")  # a different provider must not receive another provider's data
    assert "extra_content" not in other[2]["tool_calls"][0] and "thought_signature" not in other[2]["tool_calls"][0]["function"]
    assert "extra_state" not in other[2]


def test_anthropic_never_sees_other_providers_extra_data():
    from app.llm_providers.anthropic_provider import clean
    msgs = [{"role": "assistant", "content": [{"type": "text", "text": "x"},
                                              {"type": "tool_use", "id": "a", "name": "n", "input": {}, "extra": {"from": "circuit"}},
                                              {"type": "provider_state", "from": "circuit", "data": {"k": 1}}]}, {"role": "user", "content": "plain"}]
    out = clean(msgs)
    assert out[0]["content"] == [{"type": "text", "text": "x"}, {"type": "tool_use", "id": "a", "name": "n", "input": {}}]
    assert out[1] == {"role": "user", "content": "plain"}


# ---- a dropped connection is retried, and explained when it keeps failing -------------------------------------------------
def _flaky_client(fail_times, mod):
    import httpx

    calls = {"n": 0}

    class Resp:
        status_code = 200
        text = ""

        def json(self):
            return {"choices": [{"message": {"role": "assistant", "content": "ok"}}]}

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            calls["n"] += 1
            if calls["n"] <= fail_times:
                raise httpx.ConnectError("")
            return Resp()

    mod.http_client = lambda cfg: Client()
    return calls


def test_a_dropped_connection_is_retried_and_the_message_still_goes_through(monkeypatch):
    import app.llm_providers.base as base
    import app.llm_providers.openai_provider as mod
    from app.llm_providers.openai_provider import OpenAICompatible

    real_sleep = asyncio.sleep
    monkeypatch.setattr(base.asyncio, "sleep", lambda s: real_sleep(0))
    calls = _flaky_client(2, mod)
    p = OpenAICompatible({"base_url": "http://x/v1", "model": "m"})
    assert asyncio.run(p.step([{"role": "user", "content": "hi"}], [], "sys", 20)) == [{"type": "text", "text": "ok"}] and calls["n"] == 3


def test_a_connection_that_never_comes_back_is_explained_in_words(client, admin, fake, monkeypatch):
    import app.llm_providers.base as base
    import app.llm_providers.openai_provider as mod

    real_sleep = asyncio.sleep
    monkeypatch.setattr(base.asyncio, "sleep", lambda s: real_sleep(0))
    calls = _flaky_client(99, mod)
    r = client.post("/api/llm/test", headers=admin, json={"provider": "custom", "values": {"base_url": fake.url, "model": "m"}})
    assert r.status_code == 502 and calls["n"] == 3
    assert "could not reach the model service" in r.json()["detail"] and "network" in r.json()["detail"]


def test_a_network_error_from_any_provider_becomes_a_readable_message():
    import httpx
    from app.core.llm import _explain
    assert "Could not reach the model service" in _explain(httpx.ConnectError(""))
    assert "Could not reach the model service" in _explain(RuntimeError("Connection error."))  # what the Anthropic SDK says
    assert _explain(ValueError("bad")) == "ValueError: bad"
