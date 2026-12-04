import base64
import json
import os
import re

from cryptography.fernet import Fernet

from .config import settings
from .local_key import read_or_create_key


def _key() -> bytes:
    if settings.app_secret_key:
        return settings.app_secret_key.encode()
    if settings.require_external_keys:
        raise RuntimeError("APP_SECRET_KEY was not provided (expected from the OS keychain via `just`)")
    path = settings.data_dir / "secret.key"
    return read_or_create_key(path, Fernet.generate_key, protect_with_dpapi=settings.desktop_mode)


def encrypt(secrets: dict[str, str]) -> str:
    return Fernet(_key()).encrypt(json.dumps(secrets).encode()).decode() if secrets else ""


def decrypt(ciphertext: str) -> dict[str, str]:
    return json.loads(Fernet(_key()).decrypt(ciphertext.encode())) if ciphertext else {}


_VAR = re.compile(r"\$\{([A-Za-z0-9_]+)\}")
# ${basic:USER:PASS} -> base64("<secret USER>:<secret PASS>"), the value of an HTTP Basic Authorization header
_BASIC = re.compile(r"\$\{basic:([A-Za-z0-9_]+):([A-Za-z0-9_]+)\}")


def substitute(value, secrets: dict[str, str]):
    """Replace ${NAME} with that plugin's own stored secret. Unknown names become empty.

    Deliberately NO fallback to the process environment: plugin settings are admin-editable and are sent to
    whatever server the plugin points at, so `${APP_SECRET_KEY}` or `${VAULT_TOKEN}` must never resolve."""
    if isinstance(value, str):
        value = _BASIC.sub(lambda m: base64.b64encode(
            f"{secrets.get(m.group(1), '')}:{secrets.get(m.group(2), '')}".encode()).decode(), value)
        return _VAR.sub(lambda m: secrets.get(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: substitute(v, secrets) for k, v in value.items()}
    if isinstance(value, list):
        return [substitute(v, secrets) for v in value]
    return value
