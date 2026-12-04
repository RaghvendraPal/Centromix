"""Contract for LLM provider adapters. The hub keeps conversations in one neutral format (Anthropic-style content
blocks: text, tool_use, tool_result); each adapter translates to and from its provider's API."""
import asyncio
import json
import ssl
from dataclasses import dataclass, field

import httpx


class LLMError(Exception):
    """A provider problem that can be shown to the user."""


@dataclass(frozen=True)
class LLMField:
    name: str  # key in the config dict, also the setting `llm_<name>`
    label: str
    kind: str = "text"  # text | secret | bool | textarea
    required: bool = False
    default: str = ""
    help: str = ""
    placeholder: str = ""


@dataclass(frozen=True)
class LLMSpec:
    id: str
    label: str
    description: str
    fields: tuple[LLMField, ...]
    factory: "type[LLMProvider]"


class LLMProvider:
    """One configured provider. `cfg` holds the values of its fields plus the common ones (see core/llm.py)."""

    def __init__(self, cfg: dict):
        self.cfg = cfg

    async def step(self, messages: list[dict], tools: list[dict], system: str, max_tokens: int) -> list[dict]:
        """One model turn. Returns content blocks: {"type":"text","text"} / {"type":"tool_use","id","name","input"}."""
        raise NotImplementedError

    async def complete(self, prompt: str, system: str = "", max_tokens: int = 1500) -> str:
        blocks = await self.step([{"role": "user", "content": prompt}], [], system or "You are a concise assistant.", max_tokens)
        return "".join(b["text"] for b in blocks if b["type"] == "text")


def http_client(cfg: dict, timeout: float = 120) -> httpx.AsyncClient:
    """HTTP client honouring the UI's TLS settings: an extra CA bundle (companies that inspect TLS re-sign traffic with
    their own CA) or, as a last resort, verification switched off."""
    verify: "bool | ssl.SSLContext" = True
    if str(cfg.get("verify_tls", "true")).lower() == "false":
        verify = False
    elif (cfg.get("ca_cert") or "").strip():
        try:
            verify = ssl.create_default_context()
            verify.load_verify_locations(cadata=cfg["ca_cert"].strip())
        except (ssl.SSLError, ValueError) as e:
            raise LLMError(f"the CA certificate is not valid PEM text: {e}") from e
    return httpx.AsyncClient(timeout=timeout, verify=verify)


async def post_retrying(client: httpx.AsyncClient, url: str, tries: int = 3, **kw) -> httpx.Response:
    """POST, trying again when the connection could not even be opened (flaky proxies drop some TLS handshakes). Nothing was sent
    in that case, so a retry cannot repeat anything. Errors after the request went out are not retried."""
    last: Exception | None = None
    for attempt in range(tries):
        try:
            return await client.post(url, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            last = e
            await asyncio.sleep(0.5 * (attempt + 1))
    raise LLMError(f"could not reach the model service ({type(last).__name__}) after {tries} tries: the network dropped the connection. "
                   f"Try again; if it keeps happening check the network or proxy.")


def extra_headers(cfg: dict) -> dict[str, str]:
    raw = (cfg.get("headers") or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise LLMError(f"Extra headers must be a JSON object, for example {{\"X-Team\": \"abc\"}} ({e})") from e
    if not isinstance(data, dict):
        raise LLMError("Extra headers must be a JSON object")
    return {str(k): str(v) for k, v in data.items()}
