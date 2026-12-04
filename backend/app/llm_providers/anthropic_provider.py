from .base import LLMError, LLMField, LLMProvider, LLMSpec, extra_headers, http_client


def clean(messages: list[dict]) -> list[dict]:
    """Drop the extra data other providers attached to their tool calls: Anthropic rejects fields it does not know."""
    out = []
    for m in messages:
        c = m["content"]
        if isinstance(c, list):
            c = [{k: v for k, v in b.items() if k != "extra"} for b in c if b.get("type") != "provider_state"]
        out.append({**m, "content": c})
    return out


class Anthropic(LLMProvider):
    async def step(self, messages, tools, system, max_tokens):
        from anthropic import AsyncAnthropic

        if not self.cfg.get("api_key"):
            raise LLMError("no API key is configured for Anthropic")
        kw = {"api_key": self.cfg["api_key"], "http_client": http_client(self.cfg)}
        if self.cfg.get("base_url"):
            kw["base_url"] = self.cfg["base_url"]
        if extra_headers(self.cfg):
            kw["default_headers"] = extra_headers(self.cfg)
        client = AsyncAnthropic(**kw)
        try:
            resp = await client.messages.create(model=self.cfg["model"], max_tokens=max_tokens, system=system,
                                                messages=clean(messages), tools=tools or [])
        finally:
            await client.close()
        out = []
        for b in resp.content:
            if b.type == "tool_use":
                out.append({"type": "tool_use", "id": b.id, "name": b.name, "input": b.input})
            elif b.type == "text":
                out.append({"type": "text", "text": b.text})
        return out


spec = LLMSpec(
    id="anthropic", label="Anthropic (Claude)",
    description="Claude models through the Anthropic API, or any gateway that speaks the Anthropic API (set a base URL).",
    fields=(
        LLMField("api_key", "API key", "secret", required=True),
        LLMField("model", "Model", required=True, default="claude-sonnet-5-5", help="For example claude-sonnet-5-5"),
        LLMField("base_url", "Base URL (optional)", placeholder="https://api.anthropic.com",
                 help="Only for a proxy or gateway in front of the Anthropic API."),
    ),
    factory=Anthropic,
)
