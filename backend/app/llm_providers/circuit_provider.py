"""Circuit: an Azure-OpenAI-style chat service that authenticates with an OAuth client-credentials token.

1. POST <token_url> (grant_type=client_credentials, Basic client_id:client_secret) -> access_token
2. POST <base_url>/<deployment>/chat/completions?api-version=<v>   header `api-key: <token>`,
   body = normal chat completion + `"user": "{\"appkey\": \"<app key>\"}"`
"""
import asyncio
import base64
import json
import time

import httpx

from .base import LLMError, LLMField, LLMSpec, extra_headers
from .openai_provider import OpenAICompatible

_tokens: dict[tuple[str, str], tuple[str, float]] = {}  # (token url, client id) -> (token, expires_at)


async def access_token(client: httpx.AsyncClient, cfg: dict, force: bool = False) -> str:
    key = (cfg["token_url"], cfg["client_id"])
    hit = _tokens.get(key)
    if hit and hit[1] > time.time() + 60 and not force:
        return hit[0]
    basic = base64.b64encode(f"{cfg['client_id']}:{cfg['client_secret']}".encode()).decode()
    headers = {"Content-Type": "application/x-www-form-urlencoded", "Accept": "*/*", "Authorization": f"Basic {basic}"}
    last: Exception | None = None
    for attempt in range(3):
        try:
            r = await client.post(cfg["token_url"], headers=headers, data="grant_type=client_credentials")
            break
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:  # nothing was sent: safe to retry
            last = e
            await asyncio.sleep(0.4 * (attempt + 1))
    else:
        raise LLMError(f"could not reach the token endpoint ({type(last).__name__})")
    if r.status_code >= 400:
        raise LLMError(f"the token endpoint refused the client credentials ({r.status_code}): {r.text[:200]}")
    try:
        data = r.json()
        token = data["access_token"]
    except (ValueError, KeyError) as e:
        raise LLMError(f"the token endpoint did not return an access_token: {r.text[:200]}") from e
    _tokens[key] = (token, time.time() + int(data.get("expires_in") or 3600))
    return token


class Circuit(OpenAICompatible):
    async def request_parts(self, client):
        token = await access_token(client, self.cfg)
        base = self.cfg["base_url"].rstrip("/")
        url = f"{base}/{self.cfg['model']}/chat/completions?api-version={self.cfg['api_version']}"
        headers = {"Content-Type": "application/json", "Accept": "application/json", "api-key": token, **extra_headers(self.cfg)}
        return url, headers, {"user": json.dumps({"appkey": self.cfg["app_key"]})}

    async def step(self, messages, tools, system, max_tokens):
        try:
            return await super().step(messages, tools, system, max_tokens)
        except LLMError as e:
            if " 401" in str(e):  # the cached token may have been revoked: get a new one once
                _tokens.clear()
                return await super().step(messages, tools, system, max_tokens)
            raise


spec = LLMSpec(
    id="circuit", label="Circuit",
    description="Circuit chat models: an OAuth client ID and secret get an access token, which is sent as the api-key "
                "header together with your app key.",
    fields=(
        LLMField("client_id", "Client ID", required=True),
        LLMField("client_secret", "Client secret", "secret", required=True),
        LLMField("app_key", "App key", "secret", required=True, help="Sent as {\"appkey\": ...} in every request."),
        LLMField("model", "Deployment / model", required=True, help="The deployment name in the URL, for example gemini-3.1-flash-lite"),
        LLMField("base_url", "Base URL", default="https://chat-ai.cisco.com/openai/deployments",
                 help="Everything before the deployment name."),
        LLMField("token_url", "Token URL", default="https://id.cisco.com/oauth2/default/v1/token"),
        LLMField("api_version", "API version", default="2025-04-01-preview"),
    ),
    factory=Circuit,
)
