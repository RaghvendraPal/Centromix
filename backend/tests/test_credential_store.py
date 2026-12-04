"""Credential-store adapters: generic contract, switching/migration, and a real Vault (dev server)."""
import os

import httpx
import pytest

from app.credential_stores import CredentialStore, StoreError, StoreField, StoreSpec, all_specs, register

VAULT = os.environ.get("TEST_VAULT_ADDR", "http://vault-dev:8200")
VAULT_TOKEN = "dev-root-token"
PW = "correct-horse-battery"
SECRET_VALUE = "s3cr3t-value-123"


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


def vault_up() -> bool:
    try:
        return httpx.get(f"{VAULT}/v1/sys/health", timeout=2).status_code in (200, 429, 472, 473)
    except httpx.HTTPError:
        return False


needs_vault = pytest.mark.skipif(not vault_up(), reason="dev Vault not reachable (run via `just test`)")


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


@pytest.fixture(scope="module")
def plugin(client, admin):
    r = client.post("/api/plugins", headers=admin, json={
        "id": "credtest", "name": "Cred Test", "enabled": False,
        "config": {"url": "http://127.0.0.1:9/x"}, "secrets": {"TOKEN": SECRET_VALUE}})
    assert r.status_code == 201, r.text
    return "credtest"


def vault_get(ref):
    return httpx.get(f"{VAULT}/v1/secret/data/agentic-hub-test/{ref}", headers={"X-Vault-Token": VAULT_TOKEN}, timeout=5)


def db_blob_exists(ref) -> bool:
    from app.core.db import SessionLocal
    from app.core.models import SecretBlob
    with SessionLocal() as db:
        return db.get(SecretBlob, ref) is not None


VAULT_VALUES = {"address": VAULT, "token": VAULT_TOKEN, "mount": "secret", "path_prefix": "agentic-hub-test"}


def test_adapters_are_discovered_and_described(client, admin):
    r = client.get("/api/credential-store", headers=admin).json()
    ids = {s["id"] for s in r["stores"]}
    assert {"database", "vault"} <= ids and r["active"] == "database" and r["health"]["ok"]
    vault = next(s for s in r["stores"] if s["id"] == "vault")
    assert {f["name"] for f in vault["fields"]} >= {"address", "token", "mount", "path_prefix"}
    assert next(f for f in vault["fields"] if f["name"] == "token")["secret"] is True


def test_admin_only(client, admin):
    client.put("/api/settings", headers=admin, json={"values": {"allow_registration": True}})
    user = client.post("/api/auth/register", json={"email": "plain@example.com", "password": PW}).json()
    client.delete("/api/settings/allow_registration", headers=admin)
    h = hdr(user["access_token"])
    assert client.get("/api/credential-store", headers=h).status_code == 403
    assert client.put("/api/credential-store", headers=h, json={"store": "database"}).status_code == 403
    assert client.get("/api/credential-store").status_code == 401


def test_any_adapter_can_be_plugged_in(client, admin, plugin):
    """A brand-new store (in-memory) registered at runtime works with zero changes to core."""
    class MemStore(CredentialStore):
        data: dict = {}
        def get(self, ref): return dict(self.data.get(ref, {}))
        def put(self, ref, d):
            if d: self.data[ref] = dict(d)
            else: self.data.pop(ref, None)
        def delete(self, ref): self.data.pop(ref, None)

    mem = MemStore()
    register(StoreSpec(id="memory", label="Memory (test)", description="x", factory=lambda c, s: mem,
                       fields=(StoreField("label", "Label", required=True),)))
    assert "memory" in all_specs()
    # required field enforced generically from the declared schema
    assert client.post("/api/credential-store/test", headers=admin, json={"store": "memory", "values": {}}).status_code == 400
    assert client.post("/api/credential-store/test", headers=admin, json={"store": "memory", "values": {"label": "a"}}).status_code == 200
    r = client.put("/api/credential-store", headers=admin, json={"store": "memory", "values": {"label": "a"}})
    assert r.status_code == 200 and r.json()["moved"] >= 1
    assert mem.data["plugin/credtest"] == {"TOKEN": SECRET_VALUE} and not db_blob_exists("plugin/credtest")
    # app keeps working through the new store; names are still listed, values never exposed
    info = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "credtest")
    assert info["secret_names"] == ["TOKEN"] and SECRET_VALUE not in str(info)
    # back to the built-in store: credentials return, the memory store is cleaned
    assert client.put("/api/credential-store", headers=admin, json={"store": "database"}).status_code == 200
    assert db_blob_exists("plugin/credtest") and "plugin/credtest" not in mem.data


def test_unknown_store_and_bad_input(client, admin):
    assert client.post("/api/credential-store/test", headers=admin, json={"store": "nope"}).status_code == 400
    r = client.post("/api/credential-store/test", headers=admin, json={"store": "vault", "values": {"address": "ftp://x", "token": "t"}})
    assert r.status_code == 400 and "http" in r.json()["detail"]


@needs_vault
def test_vault_bad_token_is_rejected_and_nothing_switches(client, admin, plugin):
    bad = {**VAULT_VALUES, "token": "wrong-token"}
    r = client.put("/api/credential-store", headers=admin, json={"store": "vault", "values": bad})
    assert r.status_code == 400 and "denied" in r.json()["detail"].lower() or "403" in r.json()["detail"]
    assert client.get("/api/credential-store", headers=admin).json()["active"] == "database"
    assert db_blob_exists("plugin/credtest")


@needs_vault
def test_vault_switch_migrates_and_back(client, admin, plugin):
    r = client.put("/api/credential-store", headers=admin, json={"store": "vault", "values": VAULT_VALUES})
    assert r.status_code == 200, r.text
    assert r.json()["moved"] >= 1 and r.json()["removed_from_old"] is True
    state = client.get("/api/credential-store", headers=admin).json()
    assert state["active"] == "vault" and state["secrets_set"] == ["token"] and VAULT_TOKEN not in str(state)
    # the data is really in Vault, and gone from Postgres
    assert vault_get("plugin/credtest").json()["data"]["data"] == {"TOKEN": SECRET_VALUE}
    assert not db_blob_exists("plugin/credtest")
    # updating a secret through the normal API writes to Vault
    assert client.put("/api/plugins/credtest", headers=admin, json={"secrets": {"TOKEN": "rotated-456"}}).status_code == 200
    assert vault_get("plugin/credtest").json()["data"]["data"]["TOKEN"] == "rotated-456"
    # blank token on re-save keeps the saved one
    r = client.put("/api/credential-store", headers=admin, json={"store": "vault", "values": {**VAULT_VALUES, "token": ""}})
    assert r.status_code == 200
    # switch back: Postgres has it again, Vault copy removed
    assert client.put("/api/credential-store", headers=admin, json={"store": "database"}).status_code == 200
    assert db_blob_exists("plugin/credtest") and vault_get("plugin/credtest").status_code == 404
    from app.core import secret_store
    assert secret_store.get("plugin/credtest")["TOKEN"] == "rotated-456"


def _clear_selection():
    from app.core.db import SessionLocal
    from app.core.models import AppSetting
    with SessionLocal() as db:
        for k in ("credential_store", "credential_store_config"):
            row = db.get(AppSetting, k)
            if row:
                db.delete(row)
        db.commit()


def _saved_selection():
    from app.core.db import SessionLocal
    from app.core.models import AppSetting
    with SessionLocal() as db:
        row = db.get(AppSetting, "credential_store")
        return row.value if row else None


@needs_vault
def test_fresh_install_defaults_to_vault_from_env_and_persists(client, admin, monkeypatch):
    from app.core import secret_store
    from app.core.config import settings
    client.delete("/api/plugins/credtest", headers=admin)  # empty slate: no credentials anywhere
    assert secret_store.list_refs() == []
    _clear_selection()
    monkeypatch.setattr(settings, "default_credential_store", "vault")
    monkeypatch.setenv("VAULT_ADDR", VAULT)
    monkeypatch.setenv("VAULT_TOKEN", VAULT_TOKEN)
    monkeypatch.setenv("VAULT_PATH_PREFIX", "agentic-hub-test")
    secret_store.load_active()
    assert secret_store.active_id() == "vault"
    assert _saved_selection() == '"vault"'  # decided once, persisted
    d = secret_store.describe()
    assert d["config"]["address"] == VAULT and d["secrets_set"] == ["token"]  # env-supplied, never persisted
    assert secret_store.health()["ok"] is True
    # the env token is not copied into Postgres
    assert not db_blob_exists("bootstrap/vault")
    # credentials created now go to Vault
    r = client.post("/api/plugins", headers=admin, json={"id": "defvault", "name": "Def", "enabled": False,
                    "config": {"url": "http://127.0.0.1:9/x"}, "secrets": {"K": "v1"}})
    assert r.status_code == 201
    assert vault_get("plugin/defvault").json()["data"]["data"] == {"K": "v1"} and not db_blob_exists("plugin/defvault")
    client.delete("/api/plugins/defvault", headers=admin)
    assert vault_get("plugin/defvault").status_code == 404  # deleting a plugin removes its credentials from Vault


def test_existing_install_with_credentials_keeps_builtin_store(client, admin, monkeypatch):
    """Upgrading must never hide existing credentials behind a new default store."""
    from app.core import secret_store
    from app.core.config import settings
    secret_store.switch("database", {})  # make sure we are on the built-in store
    client.post("/api/plugins", headers=admin, json={"id": "legacy", "name": "Legacy", "enabled": False,
                "config": {"url": "http://127.0.0.1:9/x"}, "secrets": {"K": "old"}})
    _clear_selection()
    monkeypatch.setattr(settings, "default_credential_store", "vault")
    secret_store.load_active()
    assert secret_store.active_id() == "database" and _saved_selection() == '"database"'
    assert secret_store.get("plugin/legacy") == {"K": "old"}
    client.delete("/api/plugins/legacy", headers=admin)


def test_default_without_config_falls_back_to_builtin_without_persisting(client, monkeypatch):
    from app.core import secret_store
    from app.core.config import settings
    secret_store.switch("database", {})
    _clear_selection()
    for k in ("VAULT_ADDR", "VAULT_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(settings, "default_credential_store", "vault")
    secret_store.load_active()
    assert secret_store.active_id() == "database"  # Vault selected by default but not configured -> built-in
    assert _saved_selection() is None  # not persisted: it will pick Vault up once it is configured


@needs_vault
def test_vault_token_renewal_is_safe(client, admin):
    from app.credential_stores.vault.store import VaultStore
    r = httpx.post(f"{VAULT}/v1/auth/token/create", headers={"X-Vault-Token": VAULT_TOKEN},
                   json={"period": "1h", "policies": ["default"]}, timeout=5)
    periodic = r.json()["auth"]["client_token"]
    VaultStore({"address": VAULT}, {"token": periodic}).renew()  # renewable token: succeeds
    VaultStore({"address": VAULT}, {"token": VAULT_TOKEN}).renew()  # root token is not renewable: tolerated


def test_vault_ca_file_is_validated_and_exposed_as_a_field():
    from app.credential_stores import get_spec
    spec = get_spec("vault")
    assert "ca_cert" in {f.name for f in spec.fields}
    with pytest.raises(StoreError, match="not found"):
        spec.create({"address": "https://vault:8200", "ca_cert": "/nope/ca.crt"}, {"token": "t"})
