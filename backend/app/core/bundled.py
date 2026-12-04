"""MCP servers that ship inside the hub image. Their command is fixed, so they may run without enabling "Allow stdio MCPs from the
UI" (which exists because an arbitrary command from the UI would run on the host)."""

BUNDLED = {("python", ("-m", "app.hub_mcp.github"))}


def is_bundled(config: dict) -> bool:
    return config.get("transport") == "stdio" and (config.get("command"), tuple(config.get("args") or [])) in BUNDLED

