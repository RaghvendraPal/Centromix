import pytest

from app.core import auth, secrets
from app.core.config import settings


def test_keys_must_come_from_outside_when_required(monkeypatch):
    monkeypatch.setattr(settings, "require_external_keys", True)
    monkeypatch.setattr(settings, "app_secret_key", "")
    monkeypatch.setattr(settings, "jwt_secret", "")
    with pytest.raises(RuntimeError, match="APP_SECRET_KEY"):
        secrets.encrypt({"a": "b"})
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        auth._secret()


def test_roundtrip_with_provided_key(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setattr(settings, "require_external_keys", True)
    monkeypatch.setattr(settings, "app_secret_key", Fernet.generate_key().decode())
    assert secrets.decrypt(secrets.encrypt({"token": "t"})) == {"token": "t"}


def test_plugin_placeholders_never_resolve_from_the_process_environment(monkeypatch):
    """Plugin settings are sent to arbitrary servers: `${NAME}` may only expand to that plugin's own secrets."""
    for name in ("APP_SECRET_KEY", "JWT_SECRET", "VAULT_TOKEN", "DATABASE_URL", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(name, f"LEAK-{name}")
    cfg = {"headers": {"Authorization": "Bearer ${TOKEN}", "X-Leak": "${APP_SECRET_KEY}${VAULT_TOKEN}"},
           "env": {"DB": "${DATABASE_URL}", "KEY": "${ANTHROPIC_API_KEY}"}, "args": ["--jwt=${JWT_SECRET}"]}
    out = secrets.substitute(cfg, {"TOKEN": "plugin-own-secret"})
    assert out["headers"]["Authorization"] == "Bearer plugin-own-secret"
    assert "LEAK" not in str(out), out
    assert out["headers"]["X-Leak"] == "" and out["env"] == {"DB": "", "KEY": ""} and out["args"] == ["--jwt="]
