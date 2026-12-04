from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict

from ..core import llm, runtime_settings as rs
from ..core.auth import require_admin
from .schemas import ADMIN_ONLY, LlmTestOut, SettingOut, errors

router = APIRouter(tags=["settings"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)


class SettingsIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"values": {"llm_model": "claude-sonnet-5-5", "allow_registration": False, "session_minutes": 480}}]})
    values: dict[str, Any]  # blank secret = keep existing


@router.get("/settings", response_model=list[SettingOut], summary="List application settings",
            description="**Admin.** Settings managed in the UI. Secret values are never returned, only `has_value`.")
def get_settings():
    return rs.describe()


@router.put("/settings", response_model=list[SettingOut], responses=errors(422), summary="Save settings",
            description="**Admin.** Takes effect immediately. A blank secret keeps the stored value. Secret settings "
                        "(for example the LLM API key) are saved in the active credential store.")
def put_settings(body: SettingsIn):
    try:
        rs.update(body.values)
    except (KeyError, ValueError) as e:
        raise HTTPException(422, str(e)) from e
    return rs.describe()


@router.delete("/settings/{key}", response_model=list[SettingOut], summary="Reset a setting",
               description="**Admin.** Drops the UI value so the environment/default applies again.")
def reset_setting(key: str):
    """Drop the UI override so the env/default value applies again."""
    rs.clear(key)
    return rs.describe()


@router.post("/settings/test-llm", response_model=LlmTestOut, responses=errors(502, 503), summary="Test the LLM key",
             description="**Admin.** Sends a tiny request with the configured key and model.")
async def test_llm():
    try:
        out = await llm.complete("Reply with the single word: ok", max_tokens=10)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"{type(e).__name__}: {e}") from e
    return {"ok": True, "reply": out.strip()}
