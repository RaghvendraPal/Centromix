import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from streamlit.testing.v1 import AppTest

from app.api import auth as auth_api
from app.core import auth, runtime_settings
from app.core.db import Base

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "frontend"))
from views import focus  # noqa: E402


def test_pins_are_saved_per_user_and_validated(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'users.db').as_posix()}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    for module in (auth, auth_api):
        monkeypatch.setattr(module, "SessionLocal", session)
    monkeypatch.setattr(auth.settings, "data_dir", tmp_path)
    monkeypatch.setattr(auth.settings, "jwt_secret", "")
    monkeypatch.setattr(auth.settings, "require_external_keys", False)
    monkeypatch.setattr(auth.settings, "desktop_mode", False)
    monkeypatch.setattr(runtime_settings, "_db_values", {"allow_registration": True})
    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    pin = {"kind": "project", "key": "TEST", "name": "Test", "site": "https://example.atlassian.net", "plugin_id": "atlassian"}
    with TestClient(app) as client:
        def register(email):
            res = client.post("/api/auth/register", json={"email": email, "password": "a-strong-password"})
            assert res.status_code == 201
            return {"Authorization": f"Bearer {res.json()['access_token']}"}

        one = register("one@example.com")
        two = register("two@example.com")
        response = client.patch("/api/auth/me", headers=one, json={"preferences": {"focus_pins": [pin]}})
        assert response.status_code == 200
        assert client.get("/api/auth/me", headers=one).json()["preferences"]["focus_pins"] == [pin]
        assert not client.get("/api/auth/me", headers=two).json()["preferences"].get("focus_pins")
        assert client.patch("/api/auth/me", headers=one, json={"preferences": {"focus_pins": [{"kind": "wrong"}]}}).status_code == 422
        assert client.patch("/api/auth/me", headers=one, json={"preferences": {"focus_pins": [pin] * 21}}).status_code == 422
    engine.dispose()


def test_resource_lists_and_errors(monkeypatch):
    plugin = {"id": "test"}
    monkeypatch.setattr(focus.api, "get", lambda path: [{"name": "getConfluenceSpaces", "input_schema": {"properties": {"limit": {}}}}])
    calls = []
    def post(path, body):
        calls.append(body)
        return {"is_error": False, "json": {"results": [{"key": "ABC", "name": "Example"}]}, "text": ""}
    monkeypatch.setattr(focus.api, "post", post)
    assert focus._list(plugin, "space", "https://example.atlassian.net")[0]["key"] == "ABC"
    assert calls[0]["args"] == {"cloudId": "https://example.atlassian.net", "limit": 100}
    with pytest.raises(ValueError, match="unrecognized"):
        focus._items({"unexpected": []})
    with pytest.raises(ValueError, match="does not offer"):
        focus._list(plugin, "project", "site")


@pytest.mark.parametrize(("kind", "operation", "query", "limit_key", "result_key"), [
    ("project", "listJiraProjects", "list Jira projects", "maxResults", "values"),
    ("space", "listConfluenceSpaces", "list Confluence spaces", "limit", "results"),
])
def test_discovered_read_operations(monkeypatch, kind, operation, query, limit_key, result_key):
    plugin = {"id": "test"}
    calls = []
    monkeypatch.setattr(focus.api, "get", lambda path: [{"name": "discover"}, {"name": "executeRead"}])

    def post(path, body):
        calls.append((path, body))
        if "/discover/" in path:
            payload = {"results": [{"name": operation, "executeTool": "executeRead"}]}
        else:
            payload = {"data": {result_key: [{"key": "ABC", "name": "Example"}]}}
        return {"is_error": False, "json": payload, "text": ""}

    monkeypatch.setattr(focus.api, "post", post)
    assert focus._list(plugin, kind, "https://example.atlassian.net", approved=True)[0]["key"] == "ABC"
    assert calls[0][1] == {"args": {"query": query}, "confirm": True}
    assert calls[1][1] == {"args": {"name": operation, "cloudId": "https://example.atlassian.net",
                                  "inputs": {limit_key: 100}}, "confirm": True}


def test_discovery_must_advertise_read_operation(monkeypatch):
    monkeypatch.setattr(focus.api, "get", lambda path: [{"name": "discover"}, {"name": "executeRead"}])
    monkeypatch.setattr(focus.api, "post", lambda path, body: {
        "is_error": False, "json": {"results": [{"name": "listJiraProjects", "executeTool": "executeWrite"}]}, "text": ""})
    with pytest.raises(ValueError, match="did not advertise"):
        focus._list({"id": "test"}, "project", "site")


def test_confirmation_required_is_explained(monkeypatch):
    def post(path, body):
        assert body["confirm"] is False
        raise focus.api.ApiError(409, {"needs_confirmation": True})

    monkeypatch.setattr(focus.api, "post", post)
    with pytest.raises(ValueError, match="requires confirmation"):
        focus._call({"id": "test"}, "discover", {"query": "list Jira projects"}, False)


@pytest.mark.parametrize(("kind", "operation", "key"), [
    ("project", "listJiraProjects", "values"),
    ("space", "listConfluenceSpaces", "results"),
])
def test_discovery_json_with_additional_matches_text(monkeypatch, kind, operation, key):
    monkeypatch.setattr(focus.api, "get", lambda path: [{"name": "discover"}, {"name": "executeRead"}])
    calls = []

    def post(path, body):
        calls.append(path)
        if "/discover/" in path:
            return {"is_error": False, "json": None,
                    "text": '{"results":[{"name":"' + operation + '","executeTool":"executeRead"}]}'
                            '\n\nalso matched (15 more) — re-run discover with a narrower query'}
        return {"is_error": False, "json": {"data": {key: [{"key": "TEST", "name": "Example"}]}}, "text": ""}

    monkeypatch.setattr(focus.api, "post", post)
    assert focus._list({"id": "test"}, kind, "site", approved=True)[0]["key"] == "TEST"
    assert len(calls) == 2


@pytest.mark.parametrize("text", ["not JSON", '{"results":[]}\nunexpected server output'])
def test_discovery_rejects_unexpected_text(monkeypatch, text):
    monkeypatch.setattr(focus.api, "post", lambda path, body: {"is_error": False, "json": None, "text": text})
    with pytest.raises(ValueError, match="discover returned"):
        focus._call({"id": "test"}, "discover", {"query": "list Jira projects"}, True)


def test_links_require_https_site():
    pin = {"kind": "space", "key": "ABC", "site": "https://example.atlassian.net"}
    assert focus._link(pin) == "https://example.atlassian.net/wiki/spaces/ABC"
    assert not focus._link({**pin, "site": "http://example.atlassian.net"})
    assert not focus._link({**pin, "site": "https://example.atlassian.net/path"})


def test_projects_page_loads_and_saves_selection(monkeypatch):
    profile = {"id": "u1", "preferences": {}}
    plugin = {"id": "atlassian", "name": "Atlassian", "enabled": True, "status": "ready",
              "config": {"url": "https://mcp.atlassian.com/v2/mcp", "jira_cloud_id": "https://example.atlassian.net"}}

    def get(path, **kwargs):
        if path == "/api/auth/me":
            return profile
        if path == "/api/plugins":
            return [plugin]
        if path.endswith("/tools"):
            return [{"name": name, "input_schema": {"properties": {"limit": {}}}} for name in focus.TOOLS.values()]
        raise AssertionError(path)

    def post(path, json=None, **kwargs):
        name = path.split("/")[-2]
        rows = [{"key": "JIRA", "name": "Project"}] if name == "getVisibleJiraProjects" else [{"key": "DOC", "name": "Docs"}]
        return {"is_error": False, "json": {"results": rows}, "text": ""}

    def patch(path, json):
        profile["preferences"].update(json["preferences"])
        return profile

    monkeypatch.setattr(focus.api, "get", get)
    monkeypatch.setattr(focus.api, "post", post)
    monkeypatch.setattr(focus.api, "patch", patch)
    at = AppTest.from_string("from views.focus import projects\nprojects()").run()
    assert not at.exception
    at.button[0].click().run()
    assert not at.exception
    assert len(at.multiselect) == 1
    at.multiselect[0].set_value([0, 1]).run()
    at.button[1].click().run()
    assert not at.exception
    assert {p["key"] for p in profile["preferences"]["focus_pins"]} == {"JIRA", "DOC"}


def test_projects_page_loads_discovered_tools_with_approval(monkeypatch):
    profile = {"id": "u1", "preferences": {}}
    plugin = {"id": "atlassian", "name": "Atlassian", "enabled": True, "status": "ready",
              "config": {"url": "https://mcp.atlassian.com/v2/mcp", "jira_cloud_id": "https://example.atlassian.net"}}

    def get(path, **kwargs):
        if path == "/api/auth/me":
            return profile
        if path == "/api/plugins":
            return [plugin]
        if path.endswith("/tools"):
            return [{"name": "discover"}, {"name": "executeRead"}]
        raise AssertionError(path)

    def post(path, json=None, **kwargs):
        assert json["confirm"] is True
        if "/discover/" in path:
            project = "Jira" in json["args"]["query"]
            payload = {"results": [{"name": "listJiraProjects" if project else "listConfluenceSpaces",
                                     "executeTool": "executeRead"}]}
        else:
            project = json["args"]["name"] == "listJiraProjects"
            payload = {"data": {("values" if project else "results"): [
                {"key": "JIRA" if project else "DOC", "name": "Example"}]}}
        return {"is_error": False, "json": payload, "text": ""}

    def patch(path, json):
        profile["preferences"].update(json["preferences"])
        return profile

    monkeypatch.setattr(focus.api, "get", get)
    monkeypatch.setattr(focus.api, "post", post)
    monkeypatch.setattr(focus.api, "patch", patch)
    at = AppTest.from_string("from views.focus import projects\nprojects()").run()
    at.checkbox[0].check().run()
    at.button[0].click().run()
    assert not at.exception
    assert not at.warning
    at.multiselect[0].set_value([0, 1]).run()
    at.button[1].click().run()
    assert {p["key"] for p in profile["preferences"]["focus_pins"]} == {"JIRA", "DOC"}
