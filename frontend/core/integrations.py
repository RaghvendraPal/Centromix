"""Frontend integration discovery: integrations/<id>/__init__.py exposes PAGES = {page_key: callable}."""
import importlib
import pkgutil

import integrations as _pkg


def discover() -> dict:
    pages = {}
    for m in pkgutil.iter_modules(_pkg.__path__):
        if m.ispkg:
            mod = importlib.import_module(f"integrations.{m.name}")
            pages.update(getattr(mod, "PAGES", {}))
    return pages
