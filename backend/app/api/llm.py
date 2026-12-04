from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..core import llm, runtime_settings as rs
from ..core.auth import require_admin
from ..llm_providers import COMMON_FIELDS, LLMError, all_specs, get_spec
from .schemas import ADMIN_ONLY, LlmTestOut, Out, errors

router = APIRouter(prefix="/llm", tags=["llm"], dependencies=[Depends(require_admin)], responses=ADMIN_ONLY)


class FieldOut(Out):
    name: str
    label: str
    kind: str = Field(description="`text`, `secret`, `bool` or `textarea`.")
    required: bool
    default: str
    help: str
    placeholder: str


class ProviderOut(Out):
    id: str
    label: str
    description: str
    fields: list[FieldOut]
    common_fields: list[FieldOut]
    values: dict[str, str] = Field(description="Saved non-secret values (defaults filled in). Secrets are never returned.")
    secrets_set: list[str] = Field(description="Names of secret fields that have a saved value.")


class LlmStateOut(Out):
    active: str
    providers: list[ProviderOut]


class LlmIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"examples": [{"provider": "custom", "values": {
        "base_url": "http://host:11434/v1", "model": "llama3.1"}}]})
    provider: str
    values: dict[str, str | None] = Field(default_factory=dict, description="Field name -> value. A blank secret keeps the saved one.")


def _describe(pid: str) -> dict:
    spec = get_spec(pid)
    saved = llm.saved_values(pid)
    fields = spec.fields + COMMON_FIELDS
    return {"id": spec.id, "label": spec.label, "description": spec.description,
            "fields": [f.__dict__ for f in spec.fields], "common_fields": [f.__dict__ for f in COMMON_FIELDS],
            "values": {f.name: str(saved[f.name]) for f in fields if f.kind != "secret"},
            "secrets_set": [f.name for f in fields if f.kind == "secret" and saved.get(f.name)]}


@router.get("", response_model=LlmStateOut, summary="LLM configuration",
            description="**Admin.** The active provider and every installed provider adapter with the fields it needs "
                        "(the UI builds its form from this).")
def state():
    return {"active": llm.active_id(), "providers": [_describe(p) for p in all_specs()]}


@router.put("", response_model=LlmStateOut, responses=errors(422), summary="Save the LLM configuration",
            description="**Admin.** Saves the values for one provider and makes it the active one. Secrets are kept in "
                        "the active credential store. Values are stored per provider, so switching never sends one "
                        "provider's key to another.")
def save(body: LlmIn):
    try:
        spec = get_spec(body.provider)
    except LLMError as e:
        raise HTTPException(422, str(e)) from e
    allowed = {f.name: f for f in spec.fields + COMMON_FIELDS}
    unknown = sorted(set(body.values) - set(allowed))
    if unknown:
        raise HTTPException(422, f"unknown field(s) for {spec.label}: {', '.join(unknown)}")
    update = {"llm_provider": body.provider}
    for k, v in body.values.items():
        if v is None:
            continue
        update[f"llm.{body.provider}.{k}"] = v == "true" if allowed[k].kind == "bool" else v
    try:
        rs.update(update)
    except (KeyError, ValueError) as e:
        raise HTTPException(422, str(e)) from e
    return state()


@router.post("/test", response_model=LlmTestOut, responses=errors(502, 503), summary="Test an LLM configuration",
             description="**Admin.** Sends a tiny request using the given values (blank secrets fall back to the saved "
                         "ones). Nothing is saved or switched.")
async def test(body: LlmIn):
    try:
        get_spec(body.provider)
    except LLMError as e:
        raise HTTPException(422, str(e)) from e
    out = await llm.complete("Reply with the single word: ok", max_tokens=20, pid=body.provider, overrides=body.values)
    return {"ok": True, "reply": out.strip()}
