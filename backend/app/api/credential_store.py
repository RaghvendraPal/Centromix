from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..core import secret_store
from ..core.auth import require_admin
from ..credential_stores import StoreError
from .schemas import ADMIN_ONLY, OkOut, StoreStateOut, SwitchOut, errors

router = APIRouter(prefix="/credential-store", tags=["credential-store"], dependencies=[Depends(require_admin)],
                   responses=ADMIN_ONLY)


class StoreIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"store": "vault", "values": {"address": "https://vault.example.com:8200", "token": "<vault token>", "mount": "secret", "path_prefix": "agentic-hub"}, "migrate": True, "remove_from_old": True}]})
    store: str
    values: dict[str, str | None] = Field(default_factory=dict)  # field name -> value (blank secret = keep saved)
    migrate: bool = True  # copy existing credentials into the new store first
    remove_from_old: bool = True  # then delete them from the old store


@router.get("", response_model=StoreStateOut, summary="Credential store state",
            description="**Admin.** The active store, its non-secret settings, health, and every installed adapter with "
                        "the fields it needs (the UI builds its form from this).")
def get_state():
    return {**secret_store.describe(), "health": secret_store.health(), "refs": len(secret_store.list_refs())}


@router.post("/test", response_model=OkOut, responses=errors(400), summary="Test a credential store",
             description="**Admin.** Builds the store from the given settings (blank secrets fall back to the saved or "
                         "environment value) and writes, reads back and deletes a probe. Nothing is switched.")
def test_store(body: StoreIn):
    try:
        secret_store.test(body.store, body.values)
    except StoreError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@router.put("", response_model=SwitchOut, responses=errors(400), summary="Switch or edit the credential store",
            description="**Admin.** Makes the chosen store active. With `migrate` every credential is copied and "
                        "verified first; `remove_from_old` then deletes them from the previous store. Editing the "
                        "active store's own settings never deletes anything. Any failure leaves the current store active.")
def switch_store(body: StoreIn):
    try:
        return secret_store.switch(body.store, body.values, body.migrate, body.remove_from_old)
    except StoreError as e:
        raise HTTPException(400, str(e)) from e
