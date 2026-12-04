"""Credential-store orchestration. Generic: it knows nothing about any particular store.

Every credential (MCP tokens, OAuth tokens, the Anthropic key) is read/written through the *active*
adapter (see app/credential_stores). The admin selects it in the UI. This module:
  * keeps the selection (non-secret config in app_settings, secret config fields in the built-in store),
  * migrates credentials between stores safely (copy + verify, then switch, then clean up),
  * exposes get/put/delete used by the rest of the app.
"""
import json
import logging
import os

from sqlalchemy import update

from app.credential_stores import CredentialStore, StoreError, all_specs, get_spec

from .config import settings
from .db import SessionLocal
from .models import AppSetting, Plugin
from .secrets import decrypt

log = logging.getLogger(__name__)
PLUGIN_REF = "plugin/{}"
SETTING_REF = "setting/{}"
BOOTSTRAP_REF = "bootstrap/{}"  # a store's own secret fields (e.g. a Vault token) live in the built-in store

_builtin: CredentialStore | None = None
_state: dict = {"id": "database", "store": None, "config": {}, "secrets": []}


def builtin() -> CredentialStore:
    """The always-available built-in store (holds bootstrap secrets for every other store)."""
    global _builtin
    if _builtin is None:
        spec = next((s for s in all_specs().values() if s.builtin), None)
        if spec is None:
            raise StoreError("no built-in credential store is installed")
        _builtin = spec.create({}, {})
    return _builtin


def _builtin_id() -> str:
    return next(s.id for s in all_specs().values() if s.builtin)


# ---- facade used by the rest of the app --------------------------------------
def active_id() -> str:
    return _state["id"]


def store() -> CredentialStore:
    return _state["store"] or builtin()


def get(ref: str) -> dict[str, str]:
    return store().get(ref)


def put(ref: str, data: dict[str, str]) -> None:
    store().put(ref, data)


def delete(ref: str) -> None:
    store().delete(ref)


# ---- persisted selection -----------------------------------------------------
def _read_selection() -> tuple[str, dict]:
    with SessionLocal() as db:
        p, c = db.get(AppSetting, "credential_store"), db.get(AppSetting, "credential_store_config")
    return (json.loads(p.value) if p else _builtin_id()), (json.loads(c.value) if c else {})


def _write_selection(store_id: str, config: dict) -> None:
    with SessionLocal() as db:
        for key, val in (("credential_store", store_id), ("credential_store_config", config)):
            row = db.get(AppSetting, key) or AppSetting(key=key, is_secret=False)
            row.value = json.dumps(val)
            db.add(row)
        db.commit()


def _saved_secrets(store_id: str) -> dict:
    return builtin().get(BOOTSTRAP_REF.format(store_id)) if store_id != _builtin_id() else {}


def _env_value(f) -> str:
    return os.environ.get(f.env, "") if f.env else ""


def _resolve(spec, values: dict) -> tuple[dict, dict, dict]:
    """Merge submitted values with saved secrets, environment variables and defaults, using the adapter's declared
    fields. Precedence: submitted > saved > environment > default (blank secret = keep the saved one).
    Returns (config, secrets_to_use, secrets_to_persist); environment-supplied secrets are never persisted."""
    saved = _saved_secrets(spec.id)
    cfg, use, persist = {}, {}, {}
    for f in spec.fields:
        v = values.get(f.name)
        if f.secret:
            keep = v or saved.get(f.name)
            if keep:
                use[f.name] = persist[f.name] = keep
            elif _env_value(f):
                use[f.name] = _env_value(f)
        else:
            cfg[f.name] = v if v not in (None, "") else (_env_value(f) or f.default)
    return cfg, use, persist


def load_active() -> None:
    """Startup. With no saved selection (fresh install) the configured default store is used - unless credentials
    already exist in the built-in store (an older install), which then stays. The decision is persisted once so it
    never flips later. If the chosen store cannot be built we fall back to the built-in store and log it."""
    with SessionLocal() as db:
        saved = db.get(AppSetting, "credential_store") is not None
    store_id, cfg = _read_selection() if saved else (_builtin_id() if list_refs() else settings.default_credential_store, {})
    try:
        spec = get_spec(store_id)
        cfg, use, _ = _resolve(spec, cfg)
        _state.update(id=store_id, store=spec.create(cfg, use), config=cfg, secrets=sorted(use))
    except StoreError as e:
        log.error("credential store '%s' not usable at startup (%s); using the built-in store", store_id, e)
        _state.update(id=_builtin_id(), store=builtin(), config={}, secrets=[])
        return
    if not saved:
        _write_selection(store_id, {})  # empty config = keep following the environment defaults


def describe() -> dict:
    """For the UI. Secret values are never included, only which secret fields are set."""
    return {"active": _state["id"], "config": _state["config"], "secrets_set": _state["secrets"],
            "stores": [s.public() for s in all_specs().values()]}


def renew() -> None:
    """Refresh the active store's own credentials (e.g. a Vault token). Errors are logged, never raised."""
    try:
        store().renew()
    except Exception as e:  # noqa: BLE001
        log.warning("credential store renewal failed: %s", e)


def list_refs() -> list[str]:
    """Every credential reference in use, found from the non-secret index in Postgres."""
    with SessionLocal() as db:
        plugins = [PLUGIN_REF.format(p.id) for p in db.query(Plugin).all() if p.secret_names]
        settings = [SETTING_REF.format(s.key) for s in db.query(AppSetting).filter(AppSetting.is_secret.is_(True)).all()]
    return plugins + settings


def health() -> dict:
    try:
        store().check()
        return {"ok": True, "error": None}
    except StoreError as e:
        return {"ok": False, "error": str(e)}


def _build(store_id: str, values: dict) -> tuple[CredentialStore, dict, dict, dict]:
    spec = get_spec(store_id)
    cfg, use, persist = _resolve(spec, values)
    return spec.create(cfg, use), cfg, use, persist


def test(store_id: str, values: dict) -> None:
    _build(store_id, values)[0].check()


def switch(store_id: str, values: dict, migrate: bool = True, remove_from_old: bool = True) -> dict:
    """Make `store_id` the active store. Credentials are copied and verified first; the selection only changes
    if everything copied, and the old store is cleaned up last."""
    old, old_id = store(), _state["id"]
    same_kind = store_id == old_id  # just editing the active store's settings (e.g. rotating its token)
    new, cfg, use, persist = _build(store_id, values)
    new.check()
    refs = list_refs() if migrate else []
    moved = 0
    for ref in refs:
        data = old.get(ref)
        if not data:
            continue
        if same_kind and new.get(ref):
            continue  # already there (old and new may even be the same location): never overwrite
        new.put(ref, data)
        if new.get(ref) != data:
            raise StoreError(f"verification failed for {ref}; nothing was switched")
        moved += 1
    if store_id != _builtin_id():
        builtin().put(BOOTSTRAP_REF.format(store_id), persist)
    _write_selection(store_id, cfg)
    _state.update(id=store_id, store=new, config=cfg, secrets=sorted(use))
    # Never delete when only editing the active store: old and new could be the same place.
    cleaned = bool(migrate and remove_from_old and not same_kind)
    if cleaned:
        for ref in refs:
            try:
                old.delete(ref)
            except Exception as e:  # noqa: BLE001
                log.warning("could not remove %s from the previous store: %s", ref, e)
        if old_id != _builtin_id():
            builtin().delete(BOOTSTRAP_REF.format(old_id))  # also drop the old store's own saved connection secret
    return {"active": store_id, "moved": moved, "removed_from_old": cleaned}


def migrate_legacy() -> None:
    """One-time: move secrets that older versions kept in plugins.secret_ciphertext / app_settings."""
    with SessionLocal() as db:
        for p in db.query(Plugin).filter(Plugin.secret_ciphertext != "").all():
            data = decrypt(p.secret_ciphertext)
            builtin().put(PLUGIN_REF.format(p.id), data)
            p.secret_names, p.secret_ciphertext = sorted(data), ""
        for s in db.query(AppSetting).filter(AppSetting.is_secret.is_(True), AppSetting.value != "").all():
            builtin().put(SETTING_REF.format(s.key), decrypt(s.value))  # legacy value was already {"v": ...}
            s.value = ""
        db.commit()
        db.execute(update(Plugin).where(Plugin.secret_names.is_(None)).values(secret_names=[]))
        db.commit()
