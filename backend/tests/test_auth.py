"""Auth flows. NOTE: assumes it creates the very first account, so it must sort before any test that registers
an admin (other modules log in as admin@example.com or register it if missing)."""
import time
from datetime import datetime, timedelta, timezone

import pytest

PW = "correct-horse-battery"


def hdr(tok):
    return {"Authorization": f"Bearer {tok}"}


def login(c, email, pw=PW):
    return c.post("/api/auth/login", json={"email": email, "password": pw})


@pytest.fixture(scope="module")
def admin(client):
    r = client.post("/api/auth/register", json={"email": "admin@example.com", "password": PW, "display_name": "Ada"})
    assert r.status_code == 201, r.text
    return r.json()


def test_public_config_before_first_user(client):
    r = client.get("/api/auth/config")
    assert r.json()["first_user"] is True and r.json()["registration_open"] is True


def test_endpoints_require_auth(client):
    assert client.get("/healthz").status_code == 200
    for path in ("/api/plugins", "/api/settings", "/api/users", "/api/webex/spaces", "/api/catalog"):
        assert client.get(path).status_code == 401, path
    assert client.post("/api/chat", json={"messages": []}).status_code == 401
    assert client.get("/api/plugins", headers=hdr("garbage")).status_code == 401


def test_first_user_becomes_admin_and_registration_closes(client, admin):
    assert admin["user"]["role"] == "admin"
    assert "password_hash" not in admin["user"]
    assert client.get("/api/auth/config").json()["registration_open"] is False
    r = client.post("/api/auth/register", json={"email": "late@example.com", "password": PW})
    assert r.status_code == 403


def test_weak_password_rejected(client, admin):
    r = client.post("/api/users", headers=hdr(admin["access_token"]),
                    json={"email": "w@example.com", "password": "short"})
    assert r.status_code == 422


def test_login_and_me(client, admin):
    assert login(client, "admin@example.com", "wrong-password-x").status_code == 401
    assert login(client, "nobody@example.com").status_code == 401
    r = login(client, "ADMIN@example.com")  # email is case-insensitive
    assert r.status_code == 200
    me = client.get("/api/auth/me", headers=hdr(r.json()["access_token"]))
    assert me.json()["email"] == "admin@example.com"


def test_token_type_confusion_and_expiry(client, admin):
    # refresh token must not work as an access token
    assert client.get("/api/auth/me", headers=hdr(admin["refresh_token"])).status_code == 401
    # expired access token
    from app.core import auth
    now = datetime.now(timezone.utc)
    expired = auth._encode({"sub": admin["user"]["id"], "iss": auth.ISSUER, "iat": now - timedelta(hours=1),
                            "exp": now - timedelta(minutes=1), "type": "access", "jti": "x"})
    r = client.get("/api/auth/me", headers=hdr(expired))
    assert r.status_code == 401 and "expired" in r.json()["detail"]


def test_refresh_and_logout_revocation(client, admin):
    tokens = login(client, "admin@example.com").json()
    r = client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200
    assert client.get("/api/auth/me", headers=hdr(r.json()["access_token"])).status_code == 200
    assert client.post("/api/auth/logout", json={"refresh_token": tokens["refresh_token"]}).status_code == 204
    assert client.post("/api/auth/refresh", json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_lockout_after_repeated_failures(client, admin):
    client.post("/api/users", headers=hdr(admin["access_token"]),
                json={"email": "lock@example.com", "password": PW})
    for _ in range(5):
        assert login(client, "lock@example.com", "bad-password-1").status_code == 401
    assert login(client, "lock@example.com").status_code == 429  # even the right password is blocked


def test_roles(client, admin):
    a = hdr(admin["access_token"])
    r = client.post("/api/users", headers=a, json={"email": "bob@example.com", "password": PW})
    assert r.status_code == 201 and r.json()["role"] == "user"
    bob = hdr(login(client, "bob@example.com").json()["access_token"])
    # user can use the app...
    assert client.get("/api/plugins", headers=bob).status_code == 200
    # ...but cannot administer
    assert client.get("/api/settings", headers=bob).status_code == 403
    assert client.get("/api/users", headers=bob).status_code == 403
    assert client.get("/api/catalog", headers=bob).status_code == 403
    assert client.post("/api/plugins", headers=bob, json={"name": "x", "config": {"url": "http://a/b"}}).status_code == 403
    assert client.put("/api/settings", headers=bob, json={"values": {"llm_model": "x"}}).status_code == 403
    # plugin config is hidden from non-admins, visible to admins
    assert all(p["config"] == {} for p in client.get("/api/plugins", headers=bob).json())
    assert any(p["config"] for p in client.get("/api/plugins", headers=a).json())


def test_last_admin_guard_and_deactivation(client, admin):
    a = hdr(admin["access_token"])
    r = client.patch(f"/api/users/{admin['user']['id']}", headers=a, json={"role": "user"})
    assert r.status_code == 409
    bob = next(u for u in client.get("/api/users", headers=a).json() if u["email"] == "bob@example.com")
    tok = login(client, "bob@example.com").json()
    assert client.patch(f"/api/users/{bob['id']}", headers=a, json={"is_active": False}).status_code == 200
    assert client.get("/api/auth/me", headers=hdr(tok["access_token"])).status_code == 401  # disabled at once
    assert login(client, "bob@example.com").status_code == 401


def test_change_password_signs_out_everywhere(client, admin):
    client.post("/api/users", headers=hdr(admin["access_token"]), json={"email": "carl@example.com", "password": PW})
    t = login(client, "carl@example.com").json()
    r = client.post("/api/auth/change-password", headers=hdr(t["access_token"]),
                    json={"current_password": "nope-nope-nope", "new_password": "another-good-pass"})
    assert r.status_code == 401
    r = client.post("/api/auth/change-password", headers=hdr(t["access_token"]),
                    json={"current_password": PW, "new_password": "another-good-pass"})
    assert r.status_code == 204
    assert client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401
    assert login(client, "carl@example.com", "another-good-pass").status_code == 200


def test_open_registration_toggle(client, admin):
    a = hdr(admin["access_token"])
    client.put("/api/settings", headers=a, json={"values": {"allow_registration": True}})
    r = client.post("/api/auth/register", json={"email": "open@example.com", "password": PW})
    assert r.status_code == 201 and r.json()["user"]["role"] == "user"
    assert client.post("/api/auth/register", json={"email": "open@example.com", "password": PW}).status_code == 409
    client.delete("/api/settings/allow_registration", headers=a)


def test_extend_session_rotates_and_revokes_old(client, admin):
    t = login(client, "admin@example.com").json()
    assert t["refresh_expires_in"] > 0 and t["session_warning_seconds"] > 0
    r = client.post("/api/auth/extend", json={"refresh_token": t["refresh_token"]})
    assert r.status_code == 200
    new = r.json()
    assert new["refresh_token"] != t["refresh_token"]
    assert client.get("/api/auth/me", headers=hdr(new["access_token"])).status_code == 200
    # the old refresh token is dead; the new one works; a dead one cannot extend again
    assert client.post("/api/auth/refresh", json={"refresh_token": t["refresh_token"]}).status_code == 401
    assert client.post("/api/auth/extend", json={"refresh_token": t["refresh_token"]}).status_code == 401
    assert client.post("/api/auth/refresh", json={"refresh_token": new["refresh_token"]}).status_code == 200
    assert client.post("/api/auth/extend", json={"refresh_token": "garbage"}).status_code == 401


def test_the_public_config_tells_the_login_and_the_shell_whether_remi_is_on(client):
    from app.core import runtime_settings
    r = client.get("/api/auth/config")
    assert r.status_code == 200 and r.json()["remi_enabled"] is True  # on by default
    runtime_settings._db_values["remi_enabled"] = False
    try:
        assert client.get("/api/auth/config").json()["remi_enabled"] is False
    finally:
        runtime_settings._db_values.pop("remi_enabled", None)
    assert "remi_enabled" in runtime_settings.SCHEMA and runtime_settings.SCHEMA["remi_enabled"]["type"] == "bool"  # a switch in Admin, General


def test_an_administrators_earlier_choice_under_the_old_switch_name_still_counts(client):
    import json
    from app.core import runtime_settings
    from app.core.db import SessionLocal
    from app.core.models import AppSetting
    with SessionLocal() as db:
        db.add(AppSetting(key=runtime_settings.LEGACY_KEY, value=json.dumps(False), is_secret=False))
        db.commit()
    try:
        runtime_settings.load()
        assert client.get("/api/auth/config").json()["remi_enabled"] is False
    finally:
        with SessionLocal() as db:
            db.query(AppSetting).filter(AppSetting.key == runtime_settings.LEGACY_KEY).delete()
            db.commit()
        runtime_settings.load()
    assert client.get("/api/auth/config").json()["remi_enabled"] is True
