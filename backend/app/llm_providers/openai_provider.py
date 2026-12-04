"""OpenAI and anything that speaks the OpenAI Chat Completions API (Azure OpenAI v1, Ollama, vLLM, LiteLLM, internal
gateways...)."""
import json

from .base import LLMError, LLMField, LLMProvider, LLMSpec, extra_headers, http_client, post_retrying


STANDARD_MESSAGE = {"role", "content", "tool_calls", "refusal", "annotations", "function_call", "audio", "name"}


def to_openai_messages(messages: list[dict], system: str, provider: str = "") -> list[dict]:
    """Neutral history -> chat messages. Extra data a provider attached to its own earlier answer (for example Gemini's
    `thought_signature` on tool calls) is sent back to that same provider, and only to it."""
    out = [{"role": "system", "content": system}] if system else []
    for m in messages:
        c = m["content"]
        if isinstance(c, str):
            out.append({"role": m["role"], "content": c})
        elif m["role"] == "assistant":
            text = "".join(b.get("text", "") for b in c if b.get("type") == "text")
            calls = []
            for b in c:
                if b.get("type") != "tool_use":
                    continue
                call = {"id": b["id"], "type": "function", "function": {"name": b["name"], "arguments": json.dumps(b["input"])}}
                x = b.get("extra") or {}
                if provider and x.get("from") == provider:
                    call.update(x.get("tool_call") or {})
                    call["function"].update(x.get("function") or {})
                calls.append(call)
            msg: dict = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            for b in c:
                if b.get("type") == "provider_state" and provider and b.get("from") == provider:
                    msg.update(b.get("data") or {})
            out.append(msg)
        else:  # user turn made of tool results (and possibly text)
            for b in c:
                if b.get("type") == "tool_result":
                    body = str(b.get("content", ""))
                    out.append({"role": "tool", "tool_call_id": b["tool_use_id"],
                                "content": ("error: " + body) if b.get("is_error") else body})
                elif b.get("type") == "text":
                    out.append({"role": "user", "content": b["text"]})
    return out


def to_openai_tools(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": t["name"], "description": t.get("description", ""),
                                              "parameters": t.get("input_schema") or {"type": "object", "properties": {}}}}
            for t in tools]


class OpenAICompatible(LLMProvider):
    token_param = "max_tokens"

    async def request_parts(self, client) -> tuple[str, dict, dict]:
        """(url, headers, extra body fields). Subclasses with their own auth or URL scheme override this."""
        base = (self.cfg.get("base_url") or "").rstrip("/")
        if not base:
            raise LLMError("no base URL is configured")
        headers = {"Content-Type": "application/json", **extra_headers(self.cfg)}
        if self.cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {self.cfg['api_key']}"
        return f"{base}/chat/completions", headers, {}

    async def step(self, messages, tools, system, max_tokens):
        async with http_client(self.cfg) as c:
            url, headers, extra = await self.request_parts(c)
            body = {"model": self.cfg["model"], self.token_param: max_tokens, "messages": to_openai_messages(messages, system, self.cfg.get("_provider", "")), **extra}
            if tools:
                body["tools"] = to_openai_tools(tools)
            r = await post_retrying(c, url, headers=headers, json=body)
            if r.status_code == 400 and "max_completion_tokens" in r.text and self.token_param == "max_tokens":
                body["max_completion_tokens"] = body.pop("max_tokens")  # newer models renamed the parameter
                r = await post_retrying(c, url, headers=headers, json=body)
        if r.status_code >= 400:
            raise LLMError(f"the provider answered {r.status_code}: {r.text[:300]}")
        try:
            msg = r.json()["choices"][0]["message"]
        except (KeyError, IndexError, ValueError) as e:
            raise LLMError(f"unexpected response from the provider: {r.text[:200]}") from e
        out = []
        if msg.get("content"):
            out.append({"type": "text", "text": msg["content"]})
        for tc in msg.get("tool_calls") or []:
            try:
                args = json.loads(tc["function"].get("arguments") or "{}")
            except ValueError:
                args = {}
            block = {"type": "tool_use", "id": tc["id"], "name": tc["function"]["name"], "input": args}
            extra = {k: v for k, v in tc.items() if k not in ("id", "type", "function")}
            fextra = {k: v for k, v in tc["function"].items() if k not in ("name", "arguments")}
            if extra or fextra:  # e.g. Gemini's thought signature: it must come back with the tool result
                block["extra"] = {"from": self.cfg.get("_provider", ""), "tool_call": extra, "function": fextra}
            out.append(block)
        state = {k: v for k, v in msg.items() if k not in STANDARD_MESSAGE}
        if state:
            out.append({"type": "provider_state", "from": self.cfg.get("_provider", ""), "data": state})
        return out


class OpenAI(OpenAICompatible):
    token_param = "max_completion_tokens"  # current OpenAI models reject max_tokens


spec_openai = LLMSpec(
    id="openai", label="OpenAI",
    description="GPT models through the OpenAI API.",
    fields=(
        LLMField("api_key", "API key", "secret", required=True),
        LLMField("model", "Model", required=True, help="The model name, for example gpt-4o"),
        LLMField("base_url", "Base URL", default="https://api.openai.com/v1", help="Change only for a proxy."),
    ),
    factory=OpenAI,
)

spec_custom = LLMSpec(
    id="custom", label="Custom (OpenAI-compatible)",
    description="Any server with an OpenAI-style /chat/completions endpoint: Azure OpenAI, Ollama, vLLM, LiteLLM, an "
                "internal gateway. Tool calling must be supported by the model for chat to use integrations.",
    fields=(
        LLMField("base_url", "Base URL", required=True, placeholder="http://host:11434/v1",
                 help="Everything before /chat/completions."),
        LLMField("model", "Model", required=True),
        LLMField("api_key", "API key (if the server needs one)", "secret"),
        LLMField("headers", "Extra headers (JSON, optional)", "textarea", placeholder='{"api-key": "..."}',
                 help="For servers that expect a different header than Authorization."),
    ),
    factory=OpenAICompatible,
)
