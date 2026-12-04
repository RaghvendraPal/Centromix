from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api import auth as auth_api, users as users_api
from app.core import auth, runtime_settings
from app.core.db import Base


def test_registration_and_admin_user_creation(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'users.db').as_posix()}")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    for module in (auth, auth_api, users_api):
        monkeypatch.setattr(module, "SessionLocal", session)
    monkeypatch.setattr(auth.settings, "data_dir", tmp_path)
    monkeypatch.setattr(auth.settings, "jwt_secret", "")
    monkeypatch.setattr(auth.settings, "require_external_keys", False)
    monkeypatch.setattr(auth.settings, "desktop_mode", False)
    monkeypatch.setattr(runtime_settings, "_db_values", {"allow_registration": False})

    app = FastAPI()
    app.include_router(auth_api.router, prefix="/api")
    app.include_router(users_api.router, prefix="/api")
    with TestClient(app) as client:
        assert client.get("/api/auth/config").json()["registration_open"]
        first = client.post("/api/auth/register", json={"email": "admin@example.com", "password": "a-strong-password"})
        assert first.status_code == 201
        assert first.json()["user"]["role"] == "admin"
        assert not client.get("/api/auth/config").json()["registration_open"]
        second = {"email": "user@example.com", "password": "another-strong-password"}
        assert client.post("/api/auth/register", json=second).status_code == 403
        headers = {"Authorization": f"Bearer {first.json()['access_token']}"}
        created = client.post("/api/users", headers=headers, json=second)
        assert created.status_code == 201
        assert created.json()["role"] == "user"
        runtime_settings._db_values["allow_registration"] = True
        assert client.get("/api/auth/config").json()["registration_open"]
        signup = client.post("/api/auth/register", json={"email": "signup@example.com", "password": "another-strong-password"})
        assert signup.status_code == 201
        assert signup.json()["user"]["role"] == "user"
    engine.dispose()
