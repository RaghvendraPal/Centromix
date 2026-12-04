"""The credential-store adapter contract.

A credential store keeps secrets (MCP tokens, OAuth tokens, API keys) addressed by a string `ref`
(e.g. "plugin/webex"), each ref holding a flat {name: value} dict. To add a store, create a package
`app/credential_stores/<id>/` whose __init__.py exposes `spec = StoreSpec(...)`. It is discovered
automatically; its `fields` are rendered as the configuration form in the UI. Nothing in core changes.

Rules for adapters:
  * get() returns {} for an unknown ref (never raises for "not found").
  * put() with an empty dict deletes the ref.
  * Raise StoreError(message) for anything the admin should see; the message must not contain secrets.
"""
import ipaddress
import os
import ssl
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Literal
from urllib.parse import urlparse


class StoreError(Exception):
    """A credential-store problem with a message that is safe to show to an admin."""


def check_http_url(addr: str | None, label: str = "address") -> str:
    """Shared validation for adapters that talk HTTP(S): scheme required, link-local (cloud metadata) refused."""
    addr = (addr or "").strip().rstrip("/")
    u = urlparse(addr)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise StoreError(f"{label} must start with http:// or https://")
    try:
        if ipaddress.ip_address(u.hostname).is_link_local:
            raise StoreError("link-local addresses are not allowed")
    except ValueError:
        pass  # a hostname, not an IP literal
    return addr


def tls_verify(ca_cert: str | None) -> "ssl.SSLContext | bool":
    """TLS verification for outgoing calls: the system store, or a private CA bundle you point at."""
    ca = (ca_cert or "").strip()
    if ca and not os.path.isfile(ca):
        raise StoreError(f"CA certificate file not found: {ca}")
    return ssl.create_default_context(cafile=ca) if ca else True


class CredentialStore(ABC):
    @abstractmethod
    def get(self, ref: str) -> dict[str, str]: ...

    @abstractmethod
    def put(self, ref: str, data: dict[str, str]) -> None: ...

    @abstractmethod
    def delete(self, ref: str) -> None: ...

    def renew(self) -> None:
        """Optional: refresh the store's own credentials (e.g. renew a Vault token). Called periodically."""

    def check(self) -> None:
        """Verify the store works: write, read back and delete a probe. Adapters may extend this
        (e.g. validate a token first) but should call super().check()."""
        ref, probe = "_healthcheck", {"probe": datetime.utcnow().isoformat()}
        try:
            self.put(ref, probe)
            ok = self.get(ref) == probe
            self.delete(ref)
        except StoreError:
            raise
        except Exception as e:  # noqa: BLE001
            raise StoreError(f"{type(e).__name__}: {e}"[:300]) from e
        if not ok:
            raise StoreError("read-back did not match what was written")


@dataclass(frozen=True)
class StoreField:
    """One configuration input. `secret` fields are never returned by the API and never put in config."""

    name: str
    label: str
    kind: Literal["text", "bool", "select"] = "text"
    secret: bool = False
    required: bool = False
    default: str = ""
    help: str = ""
    options: tuple[str, ...] = ()
    env: str = ""  # optional environment variable that supplies the value when nothing is saved in the UI


@dataclass(frozen=True)
class StoreSpec:
    id: str
    label: str
    description: str
    factory: Callable[[dict, dict], CredentialStore]  # (config, secrets) -> store
    fields: tuple[StoreField, ...] = field(default_factory=tuple)
    builtin: bool = False  # the built-in store is always available and holds every store's bootstrap secrets

    def validate(self, config: dict, secrets: dict) -> None:
        for f in self.fields:
            if f.required and not (secrets if f.secret else config).get(f.name):
                raise StoreError(f"{f.label} is required")

    def create(self, config: dict, secrets: dict) -> CredentialStore:
        self.validate(config, secrets)
        return self.factory(config, secrets)

    def public(self) -> dict:
        return {"id": self.id, "label": self.label, "description": self.description, "builtin": self.builtin,
                "fields": [{"name": f.name, "label": f.label, "kind": f.kind, "secret": f.secret,
                            "required": f.required, "default": f.default, "help": f.help,
                            "options": list(f.options), "env": f.env} for f in self.fields]}
