from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.api.llm import router
from app.core import runtime_settings, secret_store
from app.core.auth import require_admin
from app.core.db import Base
from app.credential_stores.database import store as database_store


def test_save_llm_with_secrets_in_sqlite(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{(tmp_path / 'settings.db').as_posix()}", connect_args={"timeout": 0.2})
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(runtime_settings, "SessionLocal", session)
    monkeypatch.setattr(database_store, "SessionLocal", session)
    monkeypatch.setattr(runtime_settings.env, "data_dir", tmp_path)
    monkeypatch.setattr(runtime_settings.env, "app_secret_key", "")
    monkeypatch.setattr(runtime_settings.env, "require_external_keys", False)
    monkeypatch.setattr(runtime_settings.env, "desktop_mode", False)
    monkeypatch.setattr(secret_store, "_state", {"id": "database", "store": database_store.DatabaseStore()})
    monkeypatch.setattr(runtime_settings, "_db_values", {})
    app = FastAPI()
    app.include_router(router, prefix="/api")
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(role="admin")

    with TestClient(app) as client:
        body = {"provider": "custom", "values": {"model": "test-model", "api_key": "test-secret",
                                                 "base_url": "https://example.invalid/v1"}}
        response = client.put("/api/llm", json=body)
        assert response.status_code == 200, response.text
        assert "test-secret" not in response.text
        provider = next(p for p in response.json()["providers"] if p["id"] == "custom")
        assert provider["values"]["model"] == "test-model"
        assert "api_key" in provider["secrets_set"]
        response = client.put("/api/llm", json={"provider": "custom", "values": {"api_key": "", "model": "updated"}})
        assert response.status_code == 200, response.text
        assert secret_store.get("setting/llm.custom.api_key") == {"v": "test-secret"}
        assert runtime_settings.get("llm.custom.model") == "updated"

        circuit = {"provider": "circuit", "values": {"client_id": "test-client", "client_secret": "test-client-secret",
                                                      "app_key": "test-app-key", "model": "test-deployment"}}
        response = client.put("/api/llm", json=circuit)
        assert response.status_code == 200, response.text
        assert "test-client-secret" not in response.text and "test-app-key" not in response.text
        provider = next(p for p in response.json()["providers"] if p["id"] == "circuit")
        assert {"client_secret", "app_key"} <= set(provider["secrets_set"])
        assert secret_store.get("setting/llm.circuit.client_secret") == {"v": "test-client-secret"}
        assert secret_store.get("setting/llm.circuit.app_key") == {"v": "test-app-key"}
    engine.dispose()
