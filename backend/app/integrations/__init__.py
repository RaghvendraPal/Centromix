import importlib
import pkgutil
from functools import lru_cache

from .base import Integration


@lru_cache(maxsize=1)
def discover() -> dict[str, Integration]:
    """Import every subpackage that exposes `integration` (drop-in modules)."""
    found: dict[str, Integration] = {}
    for m in pkgutil.iter_modules(__path__):
        if not m.ispkg:
            continue
        mod = importlib.import_module(f"{__name__}.{m.name}")
        integ = getattr(mod, "integration", None)
        if isinstance(integ, Integration):
            found[integ.id] = integ
    return found
