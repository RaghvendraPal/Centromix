import os
from pathlib import Path

from sqlalchemy.engine import URL

from pydantic_settings import BaseSettings, SettingsConfigDict

_DESKTOP_MODE = os.environ.get("DESKTOP_MODE", "").lower() == "true"
_DEFAULT_DATA_DIR = Path(
    os.environ.get(
        "DATA_DIR",
        Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "Verge Central"
        if _DESKTOP_MODE
        else Path(__file__).resolve().parents[2] / ".data",
    )
)
_DEFAULT_DATABASE_URL = (
    URL.create("sqlite", database=str(_DEFAULT_DATA_DIR / "verge.db")).render_as_string(hide_password=False)
    if _DESKTOP_MODE
    else "postgresql+psycopg://hub:hub@localhost:5432/hub"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    desktop_mode: bool = _DESKTOP_MODE
    data_dir: Path = _DEFAULT_DATA_DIR
    database_url: str = _DEFAULT_DATABASE_URL
    redis_url: str = "redis://localhost:6379/0"
    api_docs_enabled: bool = True  # serve /docs (Swagger UI) and /openapi.json
    default_credential_store: str = "database" if _DESKTOP_MODE else "vault"  # fresh install default
    require_external_keys: bool = False  # fail fast instead of generating key files (set by scripts/compose.sh)
    jwt_secret: str = ""  # optional; auto-generated into data_dir/jwt.key if empty
    cache_ttl: int = 60  # seconds, for spaces/messages caches
    app_secret_key: str = ""  # Fernet key; auto-generated into data_dir if empty

    # Seed values for the default Webex plugin (editable later from the UI)
    webex_mcp_url: str = "https://mcp.webexapis.com/mcp/webex-messaging"  # Webex Messaging MCP server (developer.webex.com/mcp/docs/messaging-mcp-server)
    webex_client_id: str = ""      # Webex integration (OAuth) credentials
    webex_client_secret: str = ""
    public_api_url: str = "https://localhost:8443"   # must match the Webex integration redirect URI base
    frontend_url: str = "https://localhost:8443"

    anthropic_api_key: str = ""
    llm_model: str = "claude-sonnet-5-5"  # legacy: used only as the Anthropic model when the LLM tab was never saved
    llm_provider: str = "anthropic"
    attention_enabled: bool = True  # the always-on background scan for things that need the user's attention
    attention_interval_minutes: int = 10  # slower sources (Webex messaging)
    attention_fast_interval_minutes: int = 3  # cheap sources: Jira, GitHub, meeting reminders
    notifications_enabled: bool = True  # a notification for each new item that needs attention
    notify_min_priority: int = 50  # items below this priority (for example "watching") do not notify
    attention_ai: bool = True  # let the model write a one-line reason for each new item
    attention_quiet_hours: str = ""  # e.g. 22:00-07:00 (UTC): no scans in that period
    llm_redaction: bool = True  # mask secrets and other sensitive values before anything is sent to a model
    remi_enabled: bool = True  # the voice assistant (Remi): a microphone switch on every page
    llm_mask_names: bool = True  # people's names that integrations return become [PERSON_n] placeholders, swapped back locally
    llm_mask_network: bool = True  # URLs, hostnames, IP addresses and SSH details become placeholders the hub swaps back locally
    llm_custom_terms: str = ""  # words that must never reach a model (project names, customers), separated by ; or new lines
    llm_redact_emails: bool = True  # mask email addresses; the hub swaps them back into tool calls and answers locally
    agent_routing: bool = True  # route each chat message to the specialist agents it needs

    allow_registration: bool = False
    access_token_minutes: int = 15
    session_minutes: int = 480  # lifetime of a sign-in (refresh token)
    session_warning_seconds: int = 300  # warn the user this long before it ends
    allow_stdio_from_ui: bool = False  # stdio MCPs execute commands on this host
    mcp_connect_timeout: float = 20
    mcp_call_timeout: float = 30
    mcp_supervisor_interval: float = 30  # seconds between checks that enabled MCP sessions are still alive


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
