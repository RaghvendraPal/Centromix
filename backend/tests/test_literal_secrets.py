"""Credentials go to the credential store, never to the plain-text settings in Postgres, and a store failure
never leaves a half-saved plugin."""
import json

import pytest

from app.credential_stores import StoreError

PW = "correct-horse-battery"


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


def create(client, admin, pid="litcheck", secrets=None, **cfg):
    return client.post("/api/plugins", headers=admin, json={
        "id": pid, "name": "Lit", "enabled": False, "secrets": secrets or {},
        "config": {"transport": "streamable_http", "url": "http://127.0.0.1:9/x", **cfg}})


@pytest.mark.parametrize("cfg", [
    {"headers": {"Authorization": "Bearer ghp_literal123"}},
    {"headers": {"X-Api-Key": "abc123"}},
    {"headers": {"Cookie": "session=abc"}},
    {"env": {"SONARQUBE_TOKEN": "squ_abc"}},
    {"env": {"DB_PASSWORD": "hunter2"}},
    {"transport": "stdio", "command": "mcp-server", "args": ["--token=abc123"]},
    {"url": "https://user:pw@mcp.example.com/x"},
    {"url": "https://mcp.example.com/x?api_key=abc123"},
])
def test_literal_credentials_in_settings_are_refused_with_guidance(client, admin, cfg, monkeypatch):
    from app.core import runtime_settings
    monkeypatch.setattr(runtime_settings, "get", lambda k: True if k == "allow_stdio_from_ui" else runtime_settings._db_values.get(k))
    try:
        r = create(client, admin, **cfg)
        assert r.status_code == 422, r.text
        msg = r.json()["detail"]
        assert "credential" in msg and "Secrets box" in msg and "${TOKEN}" in msg
    finally:
        client.delete("/api/plugins/litcheck", headers=admin)


@pytest.mark.parametrize("cfg", [
    {"headers": {"Authorization": "Bearer ${TOKEN}"}},                 # placeholder: the value lives in the store
    {"headers": {"Accept": "application/json", "X-Team": "platform"}},  # not credential-looking
    {"env": {"SONARQUBE_URL": "https://sonar.example.com", "SONARQUBE_TOKEN": "${SONARQUBE_TOKEN}"}},
    {"env": {"API_KEY": ""}},                                           # empty: nothing typed
    {"url": "https://mcp.example.com/x?token=${TOKEN}&q=1"},
    {"url": "https://mcp.example.com/x?page=2"},
])
def test_placeholders_and_ordinary_values_are_accepted(client, admin, cfg):
    try:
        assert create(client, admin, **cfg).status_code == 201
    finally:
        client.delete("/api/plugins/litcheck", headers=admin)


def test_edit_path_is_checked_too(client, admin):
    try:
        assert create(client, admin).status_code == 201
        r = client.put("/api/plugins/litcheck", headers=admin, json={"config": {
            "transport": "streamable_http", "url": "http://127.0.0.1:9/x", "headers": {"Authorization": "Bearer literal"}}})
        assert r.status_code == 422 and "Secrets box" in r.json()["detail"]
    finally:
        client.delete("/api/plugins/litcheck", headers=admin)


def test_secrets_box_values_go_to_the_store_and_never_into_the_database_row(client, admin):
    from app.core import secret_store
    from app.core.db import SessionLocal
    from app.core.models import Plugin
    try:
        r = create(client, admin, secrets={"TOKEN": "tok-very-secret"}, headers={"Authorization": "Bearer ${TOKEN}"})
        assert r.status_code == 201
        assert secret_store.get("plugin/litcheck") == {"TOKEN": "tok-very-secret"}  # in the active credential store
        with SessionLocal() as db:
            row = db.get(Plugin, "litcheck")
            dump = json.dumps([row.config, row.secret_names, row.tool_overrides, row.secret_ciphertext])
        assert "tok-very-secret" not in dump  # Postgres only has the name and the ${TOKEN} placeholder
        assert row.secret_names == ["TOKEN"] and row.config["headers"]["Authorization"] == "Bearer ${TOKEN}"
        assert "tok-very-secret" not in r.text
    finally:
        client.delete("/api/plugins/litcheck", headers=admin)
        assert secret_store.get("plugin/litcheck") == {}  # deleting the plugin deleted its credentials


def test_credential_store_failure_leaves_no_half_saved_plugin(client, admin, monkeypatch):
    from app.core import secret_store

    def boom(ref, data):
        raise StoreError("store is down")

    monkeypatch.setattr(secret_store, "put", boom)
    r = create(client, admin, secrets={"TOKEN": "t"})
    assert r.status_code == 502 and "credential store" in r.json()["detail"] and "store is down" in r.json()["detail"]
    assert "litcheck" not in [p["id"] for p in client.get("/api/plugins", headers=admin).json()]  # no plugin without credentials


def test_credential_store_failure_on_edit_changes_nothing(client, admin, monkeypatch):
    from app.core import secret_store
    try:
        assert create(client, admin, secrets={"TOKEN": "old"}).status_code == 201

        def boom(ref, data):
            raise StoreError("store is down")

        monkeypatch.setattr(secret_store, "put", boom)
        r = client.put("/api/plugins/litcheck", headers=admin, json={"name": "Renamed", "secrets": {"TOKEN": "new", "EXTRA": "x"}})
        assert r.status_code == 502
        monkeypatch.undo()
        info = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "litcheck")
        assert info["name"] == "Lit" and info["secret_names"] == ["TOKEN"]  # name and secret names unchanged
        assert secret_store.get("plugin/litcheck") == {"TOKEN": "old"}
    finally:
        client.delete("/api/plugins/litcheck", headers=admin)


def test_a_missing_secret_is_named_instead_of_failing_with_an_obscure_error(client, admin):
    """The mistake behind `Illegal header value b'Bearer '`: the header refers to ${TOKEN} but no TOKEN was entered."""
    from app.core import secret_store
    try:
        r = client.post("/api/plugins", headers=admin, json={
            "id": "needsecret", "name": "Needs Secret", "enabled": True,
            "config": {"transport": "streamable_http", "url": "http://127.0.0.1:9/mcp",
                       "headers": {"Authorization": "Bearer ${ATLAS_TOKEN}"}}})
        assert r.status_code == 201
        info = r.json()
        assert info["status"] == "error" and "missing secret(s): ATLAS_TOKEN" in info["error"] and "Secrets box" in info["error"]
        assert "Illegal header" not in info["error"]
        # entering the secret clears that message (the connection itself may still fail: nothing listens there)
        info = client.put("/api/plugins/needsecret", headers=admin, json={"secrets": {"ATLAS_TOKEN": "x"}}).json()
        assert "missing secret" not in (info["error"] or "")
        assert secret_store.get("plugin/needsecret") == {"ATLAS_TOKEN": "x"}
    finally:
        client.delete("/api/plugins/needsecret", headers=admin)


def test_secrets_that_are_set_do_not_trigger_the_message(client, admin):
    try:
        r = client.post("/api/plugins", headers=admin, json={
            "id": "hassecret", "name": "Has Secret", "enabled": True, "secrets": {"T1": "a", "T2": "b"},
            "config": {"transport": "streamable_http", "url": "http://127.0.0.1:9/mcp",
                       "headers": {"Authorization": "Bearer ${T1}"}, "env": {"X": "${T2}"}}})
        assert "missing secret" not in (r.json()["error"] or "")
    finally:
        client.delete("/api/plugins/hassecret", headers=admin)
