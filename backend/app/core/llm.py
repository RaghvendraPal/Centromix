"""The LLM used by chat and summaries. Which provider and model is chosen in the UI (LLM tab); the adapters live in
app/llm_providers. Settings are stored per provider (`llm.<provider>.<field>`), so switching provider never sends one
provider's key to another."""
import httpx
from fastapi import HTTPException

from . import guard, runtime_settings as rs
from ..llm_providers import COMMON_FIELDS, LLMError, get_spec
from .runtime_settings import rt


def active_id() -> str:
    return rt.llm_provider or "anthropic"


def saved_values(pid: str) -> dict[str, str]:
    """Saved (or default) value of every field of a provider. Secrets included: for internal use only."""
    spec = get_spec(pid)
    out = {}
    for f in spec.fields + COMMON_FIELDS:
        v = rs.get(f"llm.{pid}.{f.name}")
        out[f.name] = f.default if v in (None, "") else v
    if pid == "anthropic":  # settings saved before providers existed
        out["api_key"] = out["api_key"] or rt.anthropic_api_key
        if out["model"] == spec.fields[1].default and rt.llm_model:
            out["model"] = rt.llm_model
    return out


def build_config(pid: str, overrides: dict | None = None) -> dict:
    cfg = saved_values(pid)
    for k, v in (overrides or {}).items():
        if k in cfg and v is not None and not (k == "api_key" and v == ""):  # a blank secret keeps the saved one
            cfg[k] = v
    return cfg


def provider(pid: str | None = None, overrides: dict | None = None):
    pid = pid or active_id()
    try:
        spec = get_spec(pid)
    except LLMError as e:
        raise HTTPException(503, str(e)) from e
    cfg = {**build_config(pid, overrides), "_provider": pid}  # the adapter needs to know who it is (see openai_provider)
    missing = [f.label for f in spec.fields if f.required and not cfg.get(f.name)]
    if missing:
        raise HTTPException(503, f"The LLM is not configured: {spec.label} needs {', '.join(missing)}. "
                                 f"Set it in Settings > LLM.")
    return spec.factory(cfg)


async def step(messages: list[dict], tools: list[dict], system: str, max_tokens: int = 2000, **kw) -> list[dict]:
    await guard.refresh()
    messages, system = guard.prepare(messages), guard.clean(system)  # nothing sensitive leaves the hub: see core/guard.py
    try:
        blocks = await provider(**kw).step(messages, tools, system, max_tokens)
        blocks = [{**b, "text": guard.clean(b["text"])} if b.get("type") == "text" and isinstance(b.get("text"), str) else b for b in blocks]
        return guard.restore(blocks)  # the real URLs and hosts go back into the answer and the tool-call arguments, here, never at the model
    except HTTPException:
        raise
    except LLMError as e:
        raise HTTPException(502, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, _explain(e)) from e


def _explain(e: Exception) -> str:
    """A network problem in words; other errors as their type and message."""
    if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.RemoteProtocolError)) or "Connection error" in str(e):
        return ("Could not reach the model service (network error). This network drops some connections; try again. "
                f"If it keeps happening check the network or proxy. ({type(e).__name__})")
    return f"{type(e).__name__}: {e}"


async def complete(prompt: str, system: str = "", max_tokens: int = 1500, **kw) -> str:
    await guard.refresh()
    prompt, system = guard.clean(prompt), guard.clean(system)
    try:
        return guard.restore(guard.clean(await provider(**kw).complete(prompt, system, max_tokens)))
    except HTTPException:
        raise
    except LLMError as e:
        raise HTTPException(502, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, _explain(e)) from e
