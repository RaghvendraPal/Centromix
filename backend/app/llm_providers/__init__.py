"""Registry of LLM provider adapters. Drop a module into this package that defines `spec` (or `spec_*`) objects and it
shows up in the UI."""
import importlib
import pkgutil
from functools import lru_cache

from .base import LLMError, LLMField, LLMProvider, LLMSpec  # noqa: F401 (re-exported)

_extra: dict[str, LLMSpec] = {}

# Fields every provider has, shown under "Advanced" in the UI.
COMMON_FIELDS = (
    LLMField("ca_cert", "Extra CA certificate (PEM, optional)", "textarea",
             help="Paste your company's root CA if connections fail with 'certificate verify failed' (networks that "
                  "inspect TLS re-sign traffic with their own CA)."),
    LLMField("verify_tls", "Verify TLS certificates", "bool", default="true",
             help="Turn off only to diagnose; it makes the connection insecure."),
    LLMField("headers", "Extra headers (JSON, optional)", "textarea"),
)


@lru_cache(maxsize=1)
def _discovered() -> dict[str, LLMSpec]:
    found: dict[str, LLMSpec] = {}
    for m in pkgutil.iter_modules(__path__):
        mod = importlib.import_module(f"{__name__}.{m.name}")
        for name in dir(mod):
            obj = getattr(mod, name)
            if name.startswith("spec") and isinstance(obj, LLMSpec):
                found[obj.id] = obj
    return found


def register(spec: LLMSpec) -> None:
    _extra[spec.id] = spec


def all_specs() -> dict[str, LLMSpec]:
    return {**_discovered(), **_extra}


def get_spec(provider_id: str) -> LLMSpec:
    try:
        return all_specs()[provider_id]
    except KeyError:
        raise LLMError(f"unknown LLM provider '{provider_id}'") from None
