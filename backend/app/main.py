import asyncio
import logging
from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.staticfiles import StaticFiles

from .api import attention as attention_api, auth as auth_api, chat, credential_store, llm as llm_api, notifications as notifications_api, plugins, skills as skills_api, settings as settings_api, users
from .integrations import discover
from .core import attention, attention_collectors, cache, runtime_settings, secret_store  # noqa: F401  (collectors register themselves)
from .core.auth import get_current_user
from .core.config import settings
from .core.db import init_db
from .core.mcp_manager import MCPClientManager
from .core.registry import PluginRegistry
from .api.schemas import HealthzOut


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    secret_store.migrate_legacy()  # one-time: move old encrypted columns into the credential store
    secret_store.load_active()  # the credential store selected in the UI
    runtime_settings.load()  # UI-managed settings (secret values come from the credential store)
    manager = MCPClientManager()
    registry = PluginRegistry(manager)
    registry.seed()
    registry.remove_desktop_demo_configuration()
    app.state.manager, app.state.registry = manager, registry
    await registry.start_all()  # connect all enabled plugins (Webex by default)

    async def _renew_loop():  # keeps e.g. a Vault app token alive (periodic tokens must be renewed)
        while True:
            await asyncio.to_thread(secret_store.renew)
            await asyncio.sleep(6 * 3600)

    async def _warm_webex():  # the first spaces load takes ~25 s: do it now, not when someone opens the page
        try:
            from .integrations.webex.adapter import WebexAdapter
            for _ in range(10):
                if manager.is_ready("webex"):
                    await WebexAdapter("webex", manager, registry.get("webex").config).list_spaces()
                    return
                await asyncio.sleep(3)
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).info("webex warm-up skipped: %s", e)

    attention.bind_app_state(app.state)
    attention_task = asyncio.create_task(attention.run_loop(app.state))  # the always-on attention scan
    warm_task = asyncio.create_task(_warm_webex())
    renew_task = asyncio.create_task(_renew_loop())
    supervisor_task = asyncio.create_task(registry.supervise())  # heals dropped MCP sessions in the background
    yield
    renew_task.cancel()
    warm_task.cancel()
    attention_task.cancel()
    supervisor_task.cancel()
    await manager.shutdown()
    await cache.close()


DESCRIPTION = """
REST API of **Centromix**: one workspace for chat and tools across pluggable MCP servers
(Webex first). The web UI is a client of this same API.

## Authentication
1. `POST /api/auth/login` (or `/register`) returns an **access token** (JWT, 15 min) and a **session token**.
2. Click **Authorize** and paste the access token, or send `Authorization: Bearer <access_token>`.
3. Renew with `POST /api/auth/refresh`; extend a session with `POST /api/auth/extend`.

Roles: **admin** (integrations, settings, credential store, users) and **user** (chat, Webex, tools).
Every operation below says which one it needs.

## Conventions
* Errors are JSON: `{"detail": "message"}`. Structured conflicts use an object, for example
  `{"detail": {"needs_confirmation": true}}`.
* **Write actions need confirmation.** Tool calls that are not known to be read-only, and sending Webex messages,
  return **409** with `needs_confirmation` until the request is repeated with `confirm: true`.
* Secrets are write-only: no endpoint ever returns a credential value (only names or a `has_value` flag).
* Rate limit: 5 failed sign-ins per account lock it for 15 minutes (**429**).
* Validation errors are **422** with the standard FastAPI body.
"""

TAGS = [
    {"name": "auth", "description": "Register, sign in, session tokens, password. Mostly public."},
    {"name": "users", "description": "Account administration. **Admin only.**"},
    {"name": "plugins", "description": "Plug in, test, enable and call MCP servers. The side menu is computed from this."},
    {"name": "oauth", "description": "OAuth sign-in for integrations that need a user token (authorization code + PKCE)."},
    {"name": "settings", "description": "Application settings managed in the UI. **Admin only.**"},
    {"name": "credential-store", "description": "Where credentials are kept (Vault by default) and switching between stores. **Admin only.**"},
    {"name": "chat", "description": "Tool-calling agent over all connected MCPs, with approval for write actions."},
    {"name": "webex", "description": "Webex spaces, mentions, messages and summaries (default integration)."},
    {"name": "notifications", "description": "What just became worth the user's attention (new items found by the scan), for the desktop app and the browser. **Admin only.**"},
    {"name": "system", "description": "Health."},
]
SWAGGER_DIR = Path(__file__).parent / "static" / "swagger"  # populated at image build (see backend/Dockerfile)

app = FastAPI(
    title="Centromix API", version="0.1.0", description=DESCRIPTION, lifespan=lifespan,
    openapi_tags=TAGS, servers=[{"url": "/", "description": "This host (through the TLS proxy)"}],
    docs_url=None, redoc_url=None, openapi_url="/openapi.json" if settings.api_docs_enabled else None,
)

if settings.api_docs_enabled:
    if SWAGGER_DIR.is_dir():  # self-hosted Swagger UI: works offline, no CDN
        app.mount("/docs-static", StaticFiles(directory=SWAGGER_DIR), name="docs-static")
        _assets = {"swagger_js_url": "/docs-static/swagger-ui-bundle.js", "swagger_css_url": "/docs-static/swagger-ui.css",
                   "swagger_favicon_url": "/docs-static/favicon-32x32.png"}
    else:
        _assets = {}  # falls back to FastAPI's default CDN assets (local development without the image build)

    @app.get("/docs", include_in_schema=False)
    def swagger_ui():
        return get_swagger_ui_html(
            openapi_url="/openapi.json", title="Centromix API", oauth2_redirect_url=None,
            swagger_ui_parameters={"persistAuthorization": True, "displayRequestDuration": True, "filter": True,
                                   "docExpansion": "list", "tryItOutEnabled": True, "defaultModelsExpandDepth": 0},
            **_assets)
app.include_router(auth_api.router, prefix="/api")  # public: register / login / refresh
app.include_router(users.router, prefix="/api")  # admin
app.include_router(plugins.router, prefix="/api")
app.include_router(plugins.public, prefix="/api")
app.include_router(chat.router, prefix="/api", dependencies=[Depends(get_current_user)])
app.include_router(settings_api.router, prefix="/api")
app.include_router(credential_store.router, prefix="/api")
app.include_router(llm_api.router, prefix="/api")
app.include_router(skills_api.router, prefix="/api")
app.include_router(attention_api.router, prefix="/api")
app.include_router(notifications_api.router, prefix="/api")
for _integ in discover().values():  # drop-in integrations
    if _integ.router:
        app.include_router(_integ.router, prefix="/api", dependencies=[Depends(get_current_user)])


@app.get("/healthz", tags=["system"], response_model=HealthzOut, summary="Health check",
         description="**Public.** Liveness plus the status of every plugin. Used by Docker and the proxy.")
def healthz():
    reg = app.state.registry
    return {"ok": True, "plugins": {r.id: reg.info(r)["status"] for r in reg.list_all()}}
