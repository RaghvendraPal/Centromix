"""Conjur credential-store adapter, tested against an in-process fake Conjur (see fakes/fake_conjur.py).
These prove the adapter's own behavior and error handling, not compatibility with a real Conjur server."""
import json

import pytest

from app.credential_stores import StoreError, get_spec
from tests.fakes.fake_conjur import FakeConjur

PW = "correct-horse-battery"
KEY = "api-key-123"


@pytest.fixture
def fake():
    f = FakeConjur(api_key=KEY).start()
    yield f
    f.stop()


def make(fake, **over):
    cfg = {"url": fake.url, "account": "dev", "login": "host/agentic-hub-app", "policy_branch": "agentic-hub", **over}
    return get_spec("conjur").create(cfg, {"api_key": KEY})


def paths(fake, method=None):
    return [p for m, p in fake.calls if method in (None, m)]


# ---- adapter ---------------------------------------------------------------------
def test_roundtrip_creates_the_variable_through_policy(fake):
    s = make(fake)
    assert s.get("plugin/webex") == {}  # unknown ref is "empty", never an error
    s.put("plugin/webex", {"TOKEN": "abc", "B": "c"})
    assert s.get("plugin/webex") == {"TOKEN": "abc", "B": "c"}
    assert json.loads(fake.variables["agentic-hub/plugin/webex"]) == {"TOKEN": "abc", "B": "c"}
    # exact wire format: login encoded, variable id encoded, variable declared by appending policy, never PUT
    assert "/authn/dev/host%2Fagentic-hub-app/authenticate" in paths(fake, "POST")
    assert "/secrets/dev/variable/agentic-hub%2Fplugin%2Fwebex" in paths(fake)
    assert "/policies/dev/policy/agentic-hub" in paths(fake, "POST")
    assert not [m for m, _ in fake.calls if m == "PUT"], "PUT would replace the whole policy branch"


def test_token_is_reused_and_renewed_after_expiry(fake):
    s = make(fake)
    s.put("plugin/a", {"K": "1"})
    s.get("plugin/a")
    s.put("plugin/a", {"K": "2"})
    assert fake.logins == 1
    fake.expire_tokens()  # server drops the token early
    assert s.get("plugin/a") == {"K": "2"}  # one transparent re-login
    assert fake.logins == 2


def test_wrong_api_key_and_unknown_login_are_explained(fake):
    bad = get_spec("conjur").create({"url": fake.url, "account": "dev", "login": "host/agentic-hub-app"}, {"api_key": "nope"})
    with pytest.raises(StoreError, match="rejected the login or API key"):
        bad.check()
    with pytest.raises(StoreError, match="rejected"):
        make(fake, login="host/someone-else").get("plugin/x")


def test_automatic_variable_creation_can_be_turned_off(fake):
    s = make(fake, create_variables="false")
    with pytest.raises(StoreError, match="ask your Conjur admin"):
        s.put("plugin/x", {"K": "v"})
    assert "/policies/dev/policy/agentic-hub" not in paths(fake)  # it must not have tried to load policy
    fake.variables["agentic-hub/plugin/x"] = None  # an admin declared it
    s.put("plugin/x", {"K": "v"})
    assert s.get("plugin/x") == {"K": "v"}


def test_missing_policy_branch_is_explained(fake):
    with pytest.raises(StoreError, match="policy branch 'nope' not found"):
        make(fake, policy_branch="nope").put("plugin/x", {"K": "v"})


def test_delete_removes_the_variable_and_is_idempotent(fake):
    s = make(fake)
    s.put("plugin/x", {"K": "v"})
    s.delete("plugin/x")
    assert "agentic-hub/plugin/x" not in fake.variables and s.get("plugin/x") == {}
    s.delete("plugin/x")  # already gone: fine
    s.put("plugin/y", {"K": "v"})
    s.put("plugin/y", {})  # empty dict means delete
    assert "agentic-hub/plugin/y" not in fake.variables


def test_delete_falls_back_to_blanking_when_removal_is_not_permitted():
    f = FakeConjur(api_key=KEY, can_delete=False).start()
    try:
        s = make(f)
        s.put("plugin/x", {"K": "secret"})
        s.delete("plugin/x")  # PATCH is forbidden (403): the value must still be neutralized
        assert s.get("plugin/x") == {} and "secret" not in f.variables["agentic-hub/plugin/x"]
    finally:
        f.stop()


def test_check_probes_and_leaves_nothing_behind_and_is_cheap_to_repeat(fake):
    s = make(fake)
    s.check()
    assert not [v for v in fake.variables if v.endswith("_healthcheck")]
    n = len(fake.calls)
    s.check()  # remembered for a few minutes: health displays do not hammer Conjur
    assert len(fake.calls) == n


def test_input_validation(fake):
    spec = get_spec("conjur")
    with pytest.raises(StoreError, match="Conjur URL"):
        spec.create({"url": "ftp://x", "account": "dev", "login": "l"}, {"api_key": "k"})
    with pytest.raises(StoreError, match="link-local"):
        spec.create({"url": "http://169.254.169.254", "account": "dev", "login": "l"}, {"api_key": "k"})
    with pytest.raises(StoreError, match="API key is required"):
        spec.create({"url": fake.url, "account": "dev", "login": "l"}, {})
    with pytest.raises(StoreError, match="not found"):
        make(fake, ca_cert="/nope/ca.pem")
    with pytest.raises(StoreError, match="unsupported credential reference"):
        make(fake).put("plugin/a b", {"K": "v"})


def test_a_variable_edited_outside_the_app_is_reported_not_trusted(fake):
    s = make(fake)
    s.put("plugin/x", {"K": "v"})
    fake.variables["agentic-hub/plugin/x"] = "not json"
    with pytest.raises(StoreError, match="does not hold JSON"):
        s.get("plugin/x")


# ---- through the API: the form is generated from the adapter, and switching works ---------------
def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/login", json={"email": "admin@example.com", "password": PW})
    if r.status_code != 200:
        r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW})
    return hdr(r.json()["access_token"])


def blob(ref) -> bool:
    from app.core.db import SessionLocal
    from app.core.models import SecretBlob
    with SessionLocal() as db:
        return db.get(SecretBlob, ref) is not None


def test_conjur_is_offered_with_a_generated_form(client, admin):
    stores = {s["id"]: s for s in client.get("/api/credential-store", headers=admin).json()["stores"]}
    fields = {f["name"]: f for f in stores["conjur"]["fields"]}
    assert {"url", "account", "login", "api_key", "policy_branch", "create_variables", "authn", "ca_cert"} == set(fields)
    assert fields["api_key"]["secret"] is True and fields["api_key"]["required"] is True
    assert fields["create_variables"]["kind"] == "bool" and fields["url"]["env"] == "CONJUR_APPLIANCE_URL"


def test_switch_to_conjur_and_back_through_the_api(client, admin, fake):
    values = {"url": fake.url, "account": "dev", "login": "host/agentic-hub-app", "api_key": KEY,
              "policy_branch": "agentic-hub", "create_variables": "true"}
    client.post("/api/plugins", headers=admin, json={"id": "cjtest", "name": "CJ Test", "enabled": False,
                "config": {"url": "http://127.0.0.1:9/x"}, "secrets": {"TOKEN": "tok-1"}})
    try:
        # a wrong API key is rejected before anything changes
        r = client.post("/api/credential-store/test", headers=admin, json={"store": "conjur", "values": {**values, "api_key": "bad"}})
        assert r.status_code == 400 and "rejected" in r.json()["detail"]
        assert client.post("/api/credential-store/test", headers=admin, json={"store": "conjur", "values": values}).status_code == 200

        r = client.put("/api/credential-store", headers=admin, json={"store": "conjur", "values": values})
        assert r.status_code == 200, r.text
        assert r.json()["moved"] >= 1 and r.json()["removed_from_old"] is True
        assert json.loads(fake.variables["agentic-hub/plugin/cjtest"]) == {"TOKEN": "tok-1"}
        assert not blob("plugin/cjtest")  # moved out of Postgres

        state = client.get("/api/credential-store", headers=admin)
        assert state.json()["active"] == "conjur" and state.json()["secrets_set"] == ["api_key"]
        assert KEY not in state.text  # the API key is never returned
        assert blob("bootstrap/conjur")  # the login secret is kept in the built-in encrypted store

        # normal edits now land in Conjur
        assert client.put("/api/plugins/cjtest", headers=admin, json={"secrets": {"TOKEN": "tok-2"}}).status_code == 200
        assert json.loads(fake.variables["agentic-hub/plugin/cjtest"]) == {"TOKEN": "tok-2"}
        info = next(p for p in client.get("/api/plugins", headers=admin).json() if p["id"] == "cjtest")
        assert info["secret_names"] == ["TOKEN"] and "tok-2" not in str(info)

        # back to the built-in store: credentials return, Conjur copy and saved login are removed
        assert client.put("/api/credential-store", headers=admin, json={"store": "database"}).status_code == 200
        assert blob("plugin/cjtest") and "agentic-hub/plugin/cjtest" not in fake.variables
        assert not blob("bootstrap/conjur")
    finally:
        from app.core import secret_store
        secret_store.switch("database", {})
        client.delete("/api/plugins/cjtest", headers=admin)
