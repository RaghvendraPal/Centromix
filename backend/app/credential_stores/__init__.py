"""Registry of credential-store adapters (auto-discovered, plus runtime register() for tests/plugins)."""
import importlib
import pkgutil
from functools import lru_cache

from .base import CredentialStore, StoreError, StoreField, StoreSpec  # noqa: F401 (re-exported)

_extra: dict[str, StoreSpec] = {}


@lru_cache(maxsize=1)
def _discovered() -> dict[str, StoreSpec]:
    found: dict[str, StoreSpec] = {}
    for m in pkgutil.iter_modules(__path__):
        if not m.ispkg:
            continue
        spec = getattr(importlib.import_module(f"{__name__}.{m.name}"), "spec", None)
        if isinstance(spec, StoreSpec):
            found[spec.id] = spec
    return found


def register(spec: StoreSpec) -> None:
    """Add an adapter at runtime (e.g. from a plugin or a test)."""
    _extra[spec.id] = spec


def all_specs() -> dict[str, StoreSpec]:
    return {**_discovered(), **_extra}


def get_spec(store_id: str) -> StoreSpec:
    try:
        return all_specs()[store_id]
    except KeyError:
        raise StoreError(f"unknown credential store '{store_id}'") from None
