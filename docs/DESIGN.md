# Verge Central: Design (as built)

A single workspace UI that talks to many tools through pluggable MCP servers, with a chat agent on top.
Streamlit UI, FastAPI backend, Postgres, Redis, HashiCorp Vault for credentials, nginx for TLS, everything in Docker
and driven by `just`. Webex is the first (and default) integration.

This document describes the system **as implemented**. Section 9 lists what is not done or not verified.

| Section | Contents |
|---|---|
| 1 | Requirements and traceability |
| 2 | Key decisions |
| 3 | High-level design (context, deployment, components, trust boundaries) |
| 4 | Low-level design (modules, classes, data model, API, frontend, configuration) |
| 5 | Flow diagrams (11 flows) |
| 6 | Security design |
| 7 | Operations and testing |
| 8 | Extending the system |
| 9 | Limitations and roadmap |

---

## 1. Requirements and traceability

### 1.1 Original requirements

| # | Requirement | Where it is met |
|---|---|---|
| R1 | Streamlit frontend, FastAPI backend | `frontend/`, `backend/app` |
| R2 | Webex agent connected through a Webex MCP | `integrations/webex` + `core/mcp_manager.py` |
| R3 | List all Webex conversations | `GET /api/webex/spaces`, page *Webex / Spaces* |
| R4 | Filter spaces and messages by mentions | `integrations/webex/mentions.py`, `?mentions_only=` |
| R5 | Summarize new messages per space | `integrations/webex/summarizer.py` (cursor per space) |
| R6 | Side menu that includes Webex | `frontend/core/navigation.py` |
| R7 | Plug and play other MCPs (Jira, Atlassian, GitHub, SonarQube, Webex Meetings, Email, Circuit) | Plugin model, catalog, generic Tools page |
| R8 | Side menu follows what is plugged in | Menu is computed from `GET /api/plugins` on every run |
| R9 | Webex enabled by default | Seeded plugin with `enabled=true` |
| R10 | Chat window answering from the integrated MCPs | `core/agent.py`, `POST /api/chat` |

### 1.2 Requirements added during delivery

| # | Requirement | Where it is met |
|---|---|---|
| A1 | One centralized app, every MCP configurable from the UI | Integrations page (catalog, custom, test, edit, enable, remove) |
| A2 | Webex via user OAuth; single user first; read and write | OAuth (PKCE), write actions gated by confirmation |
| A3 | Modular structure | `core/`, drop-in `integrations/`, drop-in `credential_stores/` |
| A4 | Postgres instead of SQLite, Redis for cache | `core/db.py`, `core/cache.py` |
| A5 | Docker-based deployment with `just` recipes | `docker-compose.yml`, `justfile`, `scripts/` |
| A6 | `.gitignore` for credentials, build files, caches | `.gitignore` |
| A7 | Everything configurable from the UI instead of `.env` | `core/runtime_settings.py`, Integrations tabs |
| A8 | Login and registration with JWT, SSO later | `core/auth.py`, `api/auth.py`, `views/auth.py` |
| A9 | Warn before the session expires (continue or sign out) | `views/session_watch.py`, `POST /api/auth/extend` |
| A10 | Professional UI, no third-party branding | `core/theme.py`, `.streamlit/config.toml` |
| A11 | Credentials in the OS keychain | Master keys and Vault keys in the keychain, injected by `scripts/compose.sh` |
| A12 | Selectable credential store, generic adapters, Vault as default | `credential_stores/`, `core/secret_store.py` |
| A15 | CyberArk Conjur as another credential-store option, provisioned from the UI and backend | `credential_stores/conjur/`, `conjur/agentic-hub-policy.yml` |
| A16 | Side-menu order: Resources directly after Users | `frontend/core/navigation.py` |
| A13 | HTTPS everywhere, nginx | `proxy/nginx.conf.template`, Vault TLS, `scripts/gen-certs.sh` |
| A14 | Swagger/OpenAPI documentation for the APIs, linked from the side menu | `api/schemas.py`, `main.py` (metadata, tags, self-hosted Swagger UI), `docs/openapi.json`, menu page *API docs* |

---

## 2. Key decisions

| # | Decision | Why | Consequence |
|---|---|---|---|
| D1 | MCP-first with a thin adapter layer. Chat uses raw MCP tools. Rich pages use a per-integration adapter. | MCP servers name tools differently. | Any MCP works in chat and on a generic Tools page. Webex also gets rich pages. |
| D2 | Plugin config lives in Postgres and is edited in the UI. YAML is only a catalog of templates. | Requirement A1. | No restarts, no file edits. |
| D3 | Drop-in packages for integrations (backend and frontend) and for credential stores. Auto-discovered. | Modularity (A3, A12). | Adding one never touches core code. |
| D4 | All credentials go through one `CredentialStore` interface. Vault is the default. | Secrets management should be replaceable and external to the app database. | Postgres holds only secret *names*. |
| D5 | Master keys and Vault keys live in the OS keychain and are injected as environment variables by `scripts/compose.sh`. | A container cannot read the host keychain. Keys should not sit in files next to the data. | The app refuses to start without the keys (`REQUIRE_EXTERNAL_KEYS`). |
| D6 | JWT access token (short) plus revocable refresh JWT recorded in Postgres. | Stateless API calls, but sessions can be revoked. | Sessions end on logout, password change, user disable, role change. |
| D7 | One public origin behind an nginx TLS proxy. `/api/*` goes to FastAPI, everything else to Streamlit. | Cookies and the OAuth callback work without cross-origin issues. API and UI ports are not published. | No plain-HTTP path to the app from the host or LAN. |
| D8 | Local CA and certificates generated by script. The CA private key is never mounted into a container. | Works offline with no external dependency. | The CA must be trusted once (`just trust-ca`) to avoid browser warnings. |
| D9 | Integrations and their credentials are workspace-wide. | Matches the original single-user scope. | Every user acts through the same connected accounts. See 9.1. |
| D10 | Chat agent is stateless on the server. The client sends the history. | No server-side session store needed. | A write action pauses the loop and returns `needs_confirmation`. |
| D11 | Redis is a cache only (no persistence). In-process fallback if Redis is down. | Cache loss must be harmless. | Webex message text is cached unencrypted for a short TTL. |
| D12 | Every response has a typed model that ignores undocumented fields. Swagger UI is self-hosted (pinned `swagger-ui-dist`, fetched at image build with scripts off). | Documentation is generated from the code and cannot drift. A field only leaves the API if it is declared. No CDN dependency, works offline. | New routes must declare a model, summary, description and errors. A test enforces it. |

---

## 3. High-level design

### 3.1 System context

```mermaid
flowchart LR
    user(["User (browser)"])
    admin(["Admin (browser)"])
    subgraph hub["Verge Central"]
        app["Web app<br/>UI + API"]
    end
    llm["LLM provider<br/>(Anthropic / OpenAI / custom)"]
    mcp["MCP servers<br/>Webex, Jira, GitHub,<br/>SonarQube, Email, Circuit ..."]
    idp["OAuth provider<br/>(Webex)"]
    kc["OS keychain<br/>(host)"]
    cs["Credential store<br/>Vault (default), Conjur,<br/>built-in database"]
    user -->|HTTPS| app
    admin -->|HTTPS| app
    app -->|tool calls, summaries| llm
    app -->|MCP over HTTP, SSE or stdio| mcp
    app -->|authorization code + PKCE| idp
    kc -.->|master keys and Vault keys<br/>injected at start| app
    app -->|credentials, TLS| cs
```

### 3.2 Deployment view

```mermaid
flowchart TB
    browser(["Browser"])
    subgraph host["Host machine"]
        kc[("OS keychain<br/>app-secret-key, jwt-secret,<br/>vault-unseal-key, vault-root-token,<br/>vault-app-token")]
        just["just + scripts/<br/>compose.sh, gen-certs.sh,<br/>vault-bootstrap.sh"]
        certs[/"certs/<br/>ca (private), server (mounted)"/]
        subgraph docker["Docker network (private)"]
            proxy["proxy: nginx<br/>443 TLS, 80 redirect"]
            ui["ui: Streamlit :8501"]
            api["api: FastAPI :8000"]
            pg[("postgres :5432")]
            redis[("redis :6379<br/>memory only")]
            vault[("vault :8200 TLS<br/>file storage")]
        end
    end
    mcp["External MCP servers"]
    llm["LLM provider"]
    browser -->|"https://localhost:8443"| proxy
    proxy -->|"/ and websocket"| ui
    proxy -->|"/api, /healthz, /docs"| api
    ui -->|"http, private network"| api
    api --> pg
    api --> redis
    api -->|"HTTPS, verified against local CA"| vault
    api --> mcp
    api --> llm
    conjur["Conjur (optional, external)"]
    api -.->|"HTTPS, only if selected"| conjur
    just -->|reads| kc
    just -->|"env vars at start"| api
    just --> certs
    certs -.->|server cert and key| proxy
    certs -.->|server cert and key| vault
    certs -.->|CA cert only| api
```

Published ports (bound to `127.0.0.1` by default): `8443` (HTTPS), `8080` (redirects to HTTPS), `8200` (Vault UI/CLI, TLS).
`api` and `ui` publish nothing.

### 3.3 Component view

```mermaid
flowchart LR
    subgraph FE["Frontend (Streamlit)"]
        nav["navigation<br/>menu = f(plugins, role)"]
        sess["session<br/>tokens, cookie, expiry"]
        views["views<br/>auth, chat, settings,<br/>users, account, tools"]
        fint["integrations/webex<br/>pages"]
        apic["api_client<br/>auth header, auto refresh"]
    end
    subgraph BE["Backend (FastAPI)"]
        routes["api routers<br/>auth, users, plugins,<br/>settings, credential-store, chat"]
        authm["auth<br/>Argon2, JWT"]
        reg["registry<br/>plugins and menu"]
        mgr["mcp_manager<br/>one task per MCP"]
        agent["agent<br/>tool-calling loop"]
        sstore["secret_store<br/>selection, migration"]
        rset["runtime_settings"]
        cache["cache<br/>Redis + fallback"]
        bint["integrations/webex<br/>adapter, mentions, summarizer"]
        cstores["credential_stores<br/>vault, database"]
    end
    views --> apic --> routes
    nav --> apic
    sess --> apic
    fint --> apic
    routes --> authm
    routes --> reg --> mgr
    routes --> sstore --> cstores
    routes --> bint --> mgr
    routes --> agent --> mgr
    agent --> sstore
    reg --> sstore
    rset --> sstore
    bint --> cache
    sstore --> cache
```

### 3.4 Trust boundaries and data classification

| Zone | Contents | Protection |
|---|---|---|
| Browser | Access token (page memory on the UI server), refresh cookie `hub_rt` | Secure, SameSite=Strict, revocable. Not HttpOnly (Streamlit limitation). |
| Edge | nginx TLS 1.2/1.3, security headers | Only entry point. Direct ports closed. |
| App network | api, ui, postgres, redis, vault | Private Docker network. Vault uses TLS even here. |
| Host keychain | Master keys, Vault unseal key, root token, app token | OS keychain access control. |
| Vault | MCP and OAuth tokens, LLM key | Vault at-rest encryption, restricted app policy. |
| Postgres | Users (Argon2 hashes), plugin config, secret names, summaries, settings | Plain, except encrypted `secret_blobs` used by the built-in store. |
| Redis | Cached spaces/messages/profile, OAuth state, lockout counters | Memory only, short TTL. |

---

## 4. Low-level design

### 4.1 Repository layout

```
agentic-hub/
  docker-compose.yml  justfile  README.md  VAULT.md (local, ignored)  .env.example  .gitignore
  scripts/        compose.sh  gen-certs.sh  keychain.sh  keychain-init.sh  vault-bootstrap.sh  vault-rotate-root.sh
  proxy/          nginx.conf.template
  vault/          vault.hcl  agentic-hub-policy.hcl
  plugins/        catalog.yaml                      templates for the Add MCP form
  certs/          ca/ (private)  server/ (mounted)  generated, ignored by git
  docs/           DESIGN.md
  backend/app/
    main.py                                         app, lifespan, router mounting
    core/           config  db  models  secrets  auth  cache  llm  oauth  registry  mcp_manager  mcp_model
                    agent  runtime_settings  secret_store
    api/            auth  users  plugins  settings  credential_store  chat
    integrations/   base.py  webex/{adapter,mentions,summarizer,models,router}   drop-in
    credential_stores/  base.py  database/  vault/                                  drop-in
  backend/tests/    auth, credential store, key handling, mentions
  frontend/
    app.py                                          entry: login gate, navigation, session watcher
    core/           api_client  session  navigation  integrations  theme
    views/          auth  chat  settings  users  account  generic_tools  session_watch
    integrations/webex/                             drop-in pages
    .streamlit/config.toml  assets/                 theme and logo
```

### 4.2 Backend modules

| Module | Responsibility |
|---|---|
| `main.py` | Lifespan: init DB, migrate legacy secrets, load credential store, load runtime settings, seed Webex, connect enabled MCPs, start the token-renewal loop. Mounts routers. Integration routers get auth automatically. |
| `core/auth.py` | Argon2 hashing, password policy, JWT issue/verify/refresh/extend/revoke, `get_current_user`, `require_admin`. |
| `core/registry.py` | Plugin CRUD, validation (stdio gate, link-local block), menu computation, status. Writes secrets via `secret_store`. |
| `core/mcp_manager.py` | One supervised asyncio task per MCP session (stdio, SSE, streamable HTTP). Tool discovery, calls with timeout, dry-run test. |
| `core/mcp_model.py` | `MCPServerConfig`: the typed, common description of any MCP. |
| `core/agent.py` | Tool-calling loop over enabled MCP tools, confirmation gate, result truncation. |
| `core/oauth.py` | OAuth 2 authorization code with PKCE, token refresh, state kept in Redis. |
| `core/secret_store.py` | Store-agnostic orchestration: selection, env defaults, safe migration, health, renewal. |
| `core/runtime_settings.py` | UI-managed settings. Secret values go through the credential store. |
| `core/cache.py` | Redis cache with in-process fallback, prefix invalidation, atomic counters. |
| `core/secrets.py` | Fernet helpers and `${NAME}` substitution. Master key from env (keychain). |
| `credential_stores/*` | Adapters. See 4.3. |
| `integrations/*` | Per-integration adapter, router and menu. See 4.4. |

### 4.3 Credential-store adapters

```mermaid
classDiagram
    class CredentialStore {
        <<abstract>>
        +get(ref) dict
        +put(ref, data)
        +delete(ref)
        +check()
        +renew()
    }
    class StoreField {
        name
        label
        kind
        secret
        required
        default
        env
    }
    class StoreSpec {
        id
        label
        description
        builtin
        fields
        validate(config, secrets)
        create(config, secrets)
    }
    class DatabaseStore
    class ConjurStore {
        url
        account
        login
        policy_branch
        create_variables
        ca_cert
        check()
    }
    class VaultStore {
        address
        mount
        path_prefix
        ca_cert
        renew()
        check()
    }
    class secret_store {
        <<module>>
        active_id()
        get(ref)
        put(ref, data)
        delete(ref)
        switch(id, values, migrate)
        load_active()
        describe()
        renew()
    }
    CredentialStore <|-- DatabaseStore
    CredentialStore <|-- VaultStore
    CredentialStore <|-- ConjurStore
    StoreSpec "1" o-- "*" StoreField
    StoreSpec ..> CredentialStore : factory creates
    secret_store ..> StoreSpec : discovers via registry
    secret_store ..> CredentialStore : uses active
```

Rules for adapters: `get` returns `{}` for an unknown ref, `put` with an empty dict deletes, errors are `StoreError` with a message that never contains secrets.
Secret fields of a store (for example the Vault token) are saved in the built-in store under `bootstrap/<store>`, or come from the environment.
Precedence when resolving a store's settings: submitted value, then saved value, then environment variable, then default.

References in use: `plugin/<id>` (MCP and OAuth tokens), `setting/<key>` (for example the LLM key), `bootstrap/<store>`.

Shipped adapters (all selectable in the UI, the form is generated from each adapter's fields):

| Adapter | Stores credentials in | Notes |
|---|---|---|
| `vault` (default) | HashiCorp Vault KV v2, path `agentic-hub/<ref>` | Runs in the stack with TLS. Token from the OS keychain. |
| `conjur` | CyberArk Conjur variables, one JSON variable per reference under a policy branch | External service (no image ships with the stack). Logs in with a host or user API key. |
| `database` | Fernet-encrypted rows in Postgres | Built-in. Also holds each store's own connection secret (`bootstrap/<store>`). |

**Conjur adapter details.** Login: `POST /authn/{account}/{login}/authenticate` with the API key (login URL-encoded, for example `host%2Fagentic-hub-app`), token sent as `Authorization: Token token="..."` and refreshed every 5 minutes (re-login once on a 401). Read and write: `GET/POST /secrets/{account}/variable/{branch}%2F{ref}`. A missing variable is declared by **appending** a one-line policy (`POST /policies/{account}/policy/{branch}`, only if "Create variables automatically" is on), and removed with a `!delete` through **modify** (`PATCH`); if removal is forbidden (403) the value is overwritten with `{}` so no credential remains. It never uses `PUT` (that replaces the whole branch). The health probe (write, read back, delete) is remembered for 5 minutes. Example policy for the admin: `conjur/agentic-hub-policy.yml`. Not supported: Conjur Cloud / Secrets Manager SaaS and the JWT, IAM and Kubernetes authenticators.

Shared helpers in `credential_stores/base.py` (`check_http_url`, `tls_verify`) give Vault and Conjur the same URL validation (scheme required, link-local refused) and private-CA TLS verification.

### 4.4 Integrations and the MCP model

```mermaid
classDiagram
    class MCPServerConfig {
        transport
        url
        command
        args
        env
        headers
        auth
        tool_map
    }
    class Plugin {
        id
        name
        enabled
        adapter
        config
        secret_names
        tool_overrides
    }
    class PluginRegistry {
        list_all()
        info(row)
        create()
        update()
        set_enabled()
        delete()
        connect(row)
    }
    class MCPClientManager {
        connect(id, config, secrets)
        disconnect(id)
        call_tool(id, tool, args)
        test(config, secrets)
        tools(id)
    }
    class Integration {
        id
        menu
        router
    }
    class WebexAdapter {
        me()
        list_spaces()
        get_messages()
        send_message()
        resolve_tool(key)
    }
    PluginRegistry --> Plugin
    PluginRegistry --> MCPClientManager
    Plugin ..> MCPServerConfig : validated as
    Integration --> WebexAdapter : webex
    WebexAdapter --> MCPClientManager
```

Plugins with no matching `Integration` still get a menu entry (generic Tools page built from each tool's JSON schema) and are available to chat.
The Webex adapter resolves tool names by keyword matching against the discovered tools. `tool_map` in the plugin config pins exact names.

### 4.5 Data model

```mermaid
erDiagram
    users ||--o{ refresh_tokens : "has sessions"
    plugins ||--o| secret_blobs : "built-in store only"
    plugins ||--o{ space_cursors : "tracks"
    plugins ||--o{ summaries : "produces"
    users {
        string id PK
        string email UK
        string display_name
        string password_hash "Argon2, null for SSO users"
        string role "admin or user"
        bool is_active
        string auth_provider "local now, SSO later"
        string external_id "IdP subject"
        datetime created_at
        datetime last_login_at
    }
    refresh_tokens {
        string jti PK
        string user_id
        datetime expires_at
        bool revoked
    }
    plugins {
        string id PK
        string name
        bool enabled
        string adapter
        json config "no secrets"
        json secret_names "names only"
        json tool_overrides
    }
    secret_blobs {
        string ref PK "plugin/id, setting/key, bootstrap/store"
        text ciphertext "Fernet"
    }
    app_settings {
        string key PK
        text value "json, empty for secrets"
        bool is_secret
    }
    space_cursors {
        string plugin_id PK
        string space_id PK
        string last_message_id
        string last_message_ts
    }
    summaries {
        int id PK
        string plugin_id
        string space_id
        text summary
        bool mentions_me
    }
```

Where each kind of secret lives:

| Secret | Where |
|---|---|
| User passwords | `users.password_hash` (Argon2) |
| MCP tokens, Webex client secret, OAuth access and refresh tokens | Active credential store, ref `plugin/<id>`. Only the names are in `plugins.secret_names`. |
| LLM API key (one per provider) | Active credential store, ref `setting/llm.<provider>.api_key` (older installs: `setting/anthropic_api_key`, still honoured for Anthropic) |
| Vault connection token (if entered in the UI) | Built-in store, ref `bootstrap/vault` |
| Fernet master key, JWT signing key | OS keychain, injected as env vars |
| Vault unseal key, root token, app token | OS keychain |

### 4.6 API surface

Auth levels: **public**, **user** (any signed-in user), **admin**.

| Area | Endpoints | Level |
|---|---|---|
| Auth | `GET /api/auth/config`, `POST /api/auth/register`, `/login`, `/refresh`, `/extend`, `/logout` | public |
| Auth | `GET /api/auth/me`, `POST /api/auth/change-password` | user |
| Users | `GET/POST /api/users`, `PATCH /api/users/{id}` | admin |
| Plugins | `GET /api/plugins` (config hidden for non-admins), `GET /api/plugins/{id}/tools`, `POST /api/plugins/{id}/tools/{tool}/call` (confirmation for non-read-only) | user |
| Plugins | `POST /api/plugins`, `PUT/DELETE /api/plugins/{id}`, `/enable`, `/disable`, `/reconnect`, `POST /api/plugins/test`, `PUT /api/plugins/{id}/tools`, `GET /api/catalog`, `GET /api/oauth/{id}/start` | admin |
| OAuth | `GET /api/oauth/{id}/launch` (opens the sign-in window; needs the admin session cookie, refuses cross-site requests), `GET /api/oauth/callback` (single-use state) | public |
| Settings | `GET/PUT /api/settings`, `DELETE /api/settings/{key}`, `POST /api/settings/test-llm` | admin |
| Credential store | `GET/PUT /api/credential-store`, `POST /api/credential-store/test` | admin |
| Chat | `POST /api/chat` | user |
| Webex | `GET /api/webex/spaces` (optional `limit` 1-500 and `offset`; the `X-Total-Count` header gives the number of matches), `/mentions`, `/summaries`; `GET /api/webex/spaces/{id}/messages` (paged: `limit` 1-200, `before` = ISO time cursor, `fresh`); `POST /api/webex/spaces/{id}/messages` (write), `POST /api/webex/summaries` | user |
| Health | `GET /healthz` | public |

Through the proxy the API is at `/api/*`, with `/healthz`, `/docs`, `/docs-static/*` and `/openapi.json` also routed to FastAPI.

#### API reference (Swagger / OpenAPI)

* **Live Swagger UI:** `https://localhost:8443/docs`, also embedded in the app as the side-menu page **API docs** (menu section *Resources*, visible to every signed-in user, with "Open in new tab" and "OpenAPI JSON" buttons).
* **Spec:** `GET /openapi.json` (OpenAPI 3.1). A snapshot is committed at `docs/openapi.json`; refresh it with `just openapi`.
* **What is documented:** overview, authentication steps and conventions (error format, write confirmation, rate limit), 9 tag groups, a summary and description for every operation, the role each needs, typed success responses with examples, the error responses each operation can return (401, 403, 404, 409, 429, 502, 503), request examples for the key payloads, and a Bearer-JWT security scheme behind the **Authorize** button.
* **Self-hosted UI:** the Swagger UI assets are installed at image build (pinned `swagger-ui-dist`, no install scripts, no telemetry) and served from `/docs-static`, so the reference works without internet access. Set `API_DOCS_ENABLED=false` to turn `/docs` and `/openapi.json` off.
* **Kept honest by tests** (`tests/test_api_docs.py`, `tests/test_webex_contract.py`): the spec validates as OpenAPI 3, every operation has a tag, summary and description, protected operations declare the security scheme and a 401 (public ones do not), admin operations document 403, write-confirmation conflicts are documented, success responses are typed, no response model can carry a credential value, and the real API is driven through a fake MCP server to prove responses match their models.

### 4.7 Frontend design

* `app.py`: sets the theme, handles the login gate (hidden navigation with only the sign-in page), then builds the navigation and runs the page.
* `core/navigation.py`: pages are computed on every run from `GET /api/plugins` and the user's role. Webex gets Spaces, Mentions and Summaries. Other plugins get a generic Tools page. The Admin section (Integrations, Users) only appears for admins. Section order: Hub, one section per plugin, Account, Admin, **Resources (API docs) last**, so it sits directly after Users (or after My account for non-admins).
* `core/session.py`: access token in `st.session_state`, refresh token in the `hub_rt` cookie (Secure, SameSite=Strict). The cookie component is mounted only for the run right after sign-in or sign-out, because keeping it mounted renders the page twice under `st.navigation`.
* `core/api_client.py`: adds the bearer header, refreshes the access token before it expires, retries once on 401, and signs the user out if the session is gone.
* `views/session_watch.py`: a fragment that reruns every 5 seconds, shows a countdown and a modal when the session is within the warning window, and signs out automatically at expiry.
* `views/settings.py`: tabs Installed, Add MCP, General, Credential store. The credential-store form is generated from the adapter's declared fields.
* **Webex Spaces page** (`integrations/webex/pages.py`): two columns on a full-width page (the usual 1200 px content cap is lifted for this page). Left, a narrow column (about a quarter): a search box and a list with only **Title** and **Last activity** (the browser's time zone, newest first). The list always loads **50 spaces at a time** (`limit=50&offset=page*50`, so only 50 rows travel to the browser even with 736 spaces) with **Previous / Next**, "Page N of M" and the total from `X-Total-Count`. A new search returns to page 1, a page that no longer exists falls back to the last one, and the open conversation stays while you page the list. Click a row to read that space on the right, whether group or direct. The chat is paged with **Newer / Older / Refresh** (25, 50 or 100 messages per page, newest page first, each page reads top to bottom). It asks the API for `limit + 1` messages: the extra one only tells whether an older page exists and is dropped, and the oldest message's `created` time becomes the `before` cursor of the next page. Message text and sender names are shown as **plain text** (`plain()` escapes every markup character, no links, images, HTML or emoji codes, capped at 5000 characters) because other people's messages are untrusted. A collapsed "Send a message" form keeps the confirmed write action.
* `core/notify.py`: confirmations are auto-dismissing toasts. A confirmation followed by a page rerun is queued in session state and shown at the start of the next run (`notify.show()` in `app.py`, also on the sign-in page), because a plain message shown right before `st.rerun()` is wiped before anyone sees it. Test results and the dismissible OAuth banner stay as on-page messages.
* `views/api_docs.py`: the **API docs** page (menu section *Resources*) embeds the Swagger UI from `/docs` (same origin through the proxy, so no cross-origin or mixed-content issues).
* `core/theme.py` and `.streamlit/config.toml`: neutral navy and blue theme, Material icons, no third-party branding.

### 4.8 Configuration

Bootstrap values (needed before the database can be reached) come from the environment. Everything else is edited in the UI.

| Setting | Where | Notes |
|---|---|---|
| `DATABASE_URL`, `REDIS_URL` | compose environment | Private network |
| `APP_SECRET_KEY`, `JWT_SECRET` | OS keychain, injected by `scripts/compose.sh` | `REQUIRE_EXTERNAL_KEYS=true`: fail fast if missing |
| `VAULT_ADDR`, `VAULT_TOKEN`, `VAULT_CACERT` | compose environment (token from keychain) | Defaults for the Vault store |
| `CONJUR_APPLIANCE_URL`, `CONJUR_ACCOUNT`, `CONJUR_AUTHN_LOGIN`, `CONJUR_AUTHN_API_KEY`, `CONJUR_POLICY_BRANCH`, `CONJUR_CERT_FILE` | optional environment | Defaults for the Conjur store, used only when nothing is saved in the UI |
| `DEFAULT_CREDENTIAL_STORE` | compose environment | `vault` |
| `HTTPS_PORT`, `HTTP_PORT`, `BIND_ADDR`, `PUBLIC_HOST`, `HSTS_MAX_AGE`, `CERT_EXTRA_SANS` | `.env` (optional) | Proxy and certificate options |
| LLM key and model, URLs, `allow_registration`, session length, warning window, cache TTL, MCP timeouts, stdio toggle | UI: Integrations > General (stored in `app_settings`, secrets in the credential store) | |
| MCP servers and their credentials | UI: Integrations > Installed / Add MCP | |
| Credential store choice and its settings | UI: Integrations > Credential store | |

---

## 5. Flow diagrams

### F1. Deploy and bootstrap

```mermaid
sequenceDiagram
    actor Op as Operator
    participant J as just deploy
    participant C as scripts/compose.sh
    participant K as OS keychain
    participant G as gen-certs.sh
    participant V as vault-bootstrap.sh
    participant D as Docker Compose
    Op->>J: just deploy
    J->>C: up -d --wait
    C->>K: read app-secret-key, jwt-secret
    K-->>C: keys (or error: run just keychain-init)
    C->>G: ensure CA and server certificate
    G-->>C: certs/ (created if missing or expiring)
    C->>V: ensure Vault is ready
    V->>D: start vault (TLS)
    alt first run
        V->>D: operator init (1 share)
        V->>K: store vault-unseal-key and vault-root-token
        V->>D: enable KV v2, write policy agentic-hub
        V->>K: store vault-app-token (periodic, restricted)
    end
    opt Vault is sealed
        V->>K: read vault-unseal-key
        V->>D: operator unseal
    end
    V-->>C: ready
    C->>K: read vault-app-token
    C->>D: up with APP_SECRET_KEY, JWT_SECRET, VAULT_TOKEN, REQUIRE_EXTERNAL_KEYS=true
    D-->>Op: postgres, redis, vault, api, ui, proxy healthy
```

### F2. A request over TLS

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as nginx :443
    participant U as Streamlit ui
    participant A as FastAPI api
    B->>N: HTTPS GET / (TLS 1.2 or 1.3)
    N->>U: proxy (Host and X-Forwarded-Proto preserved)
    U-->>B: page
    B->>N: WebSocket /_stcore/stream (Upgrade)
    N->>U: upgraded connection (long timeout)
    U->>A: HTTP on the private network (bearer token)
    A-->>U: JSON
    U-->>B: rendered update over the websocket
    B->>N: GET http://localhost:8080
    N-->>B: 301 to https://localhost:8443
    B->>N: OAuth callback /api/oauth/callback
    N->>A: proxy
```

### F3. Register, sign in, restore session

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Streamlit
    participant API as FastAPI
    participant PG as Postgres
    participant R as Redis
    U->>UI: Create account
    UI->>API: POST /api/auth/register
    API->>PG: count users
    alt first user
        API->>PG: insert user role=admin
    else registration closed
        API-->>UI: 403 ask an admin
    else allow_registration on
        API->>PG: insert user role=user
    end
    API-->>UI: access JWT + refresh JWT + user
    U->>UI: Sign in
    UI->>API: POST /api/auth/login
    API->>R: failed-attempt counter for this email
    alt 5 failures in 15 min
        API-->>UI: 429 locked
    else bad password
        API->>R: increment counter
        API-->>UI: 401
    else ok
        API->>PG: store refresh token id, update last_login
        API-->>UI: tokens
    end
    UI->>UI: access token in session state, queue cookie hub_rt
    Note over UI: On page reload the cookie is read from the request,<br/>the refresh token is exchanged for a new access token
```

### F4. Token refresh and the session-expiry prompt

```mermaid
stateDiagram-v2
    [*] --> SignedOut
    SignedOut --> Active: login or register
    Active --> Active: access token near expiry -> /auth/refresh (silent)
    Active --> Warning: session ends in less than the warning window (default 5 min)
    Warning --> Active: Stay signed in -> /auth/extend (new session, old revoked)
    Warning --> SignedOut: Sign out -> /auth/logout
    Warning --> SignedOut: ignored, session ends -> automatic sign-out
    Active --> SignedOut: logout, password change, user disabled, role changed (revoked)
    SignedOut --> [*]
```

```mermaid
sequenceDiagram
    participant W as session_watch fragment (every 5 s)
    participant S as session state
    participant API as FastAPI
    W->>S: seconds left = refresh token exp - now
    alt within warning window
        W-->>W: show countdown banner, open modal once
        alt user clicks Stay signed in
            W->>API: POST /api/auth/extend (refresh token)
            API-->>W: new access + refresh token, old one revoked
            W->>S: store tokens, queue new cookie, rerun app
        else user clicks Sign out
            W->>API: POST /api/auth/logout
            W->>S: clear tokens, queue cookie removal
        end
    else expired
        W->>S: clear tokens, show session expired message
    end
```

### F5. Add an MCP from the UI (hot reload)

```mermaid
sequenceDiagram
    actor A as Admin
    participant UI as Integrations page
    participant API as FastAPI
    participant CS as Credential store
    participant PG as Postgres
    participant M as MCPClientManager
    participant X as MCP server
    A->>UI: pick template or custom, fill fields
    UI->>API: POST /api/plugins/test (config, secrets)
    API->>M: dry-run connect and list_tools
    M->>X: initialize, list_tools
    X-->>API: tools or error
    API-->>UI: preview
    A->>UI: Save and enable
    UI->>API: POST /api/plugins
    API->>API: validate (stdio gate, no link-local)
    API->>CS: put plugin/ID secrets
    API->>PG: insert plugin (config, secret_names)
    API->>M: connect (secrets read back from the store)
    M->>X: initialize, list_tools
    API-->>UI: plugin info
    UI->>API: GET /api/plugins
    UI->>UI: menu rebuilt, chat gets the new tools on its next message
```

### F6. Webex OAuth sign-in (PKCE)

```mermaid
sequenceDiagram
    actor A as Admin
    participant UI as Streamlit
    participant API as FastAPI
    participant R as Redis
    participant W as Webex OAuth
    participant CS as Credential store
    A->>UI: click OAuth sign-in (one click)
    UI-->>A: opens a new popup window to /api/oauth/webex/launch
    A->>API: GET /launch with the session cookie (SameSite Strict)
    API->>API: check admin session, refuse cross-site requests
    API->>R: fresh state + PKCE verifier (10 min), on every visit
    API-->>A: 302 redirect to the provider authorize URL
    A->>W: sign in and consent (in the popup)
    W-->>API: redirect to /api/oauth/callback?code&state
    API->>R: take and delete state (single use)
    API->>W: token request (code, verifier, client id/secret)
    W-->>API: access and refresh token
    API->>CS: put plugin/webex (tokens, expiry)
    API->>API: connect MCP with the new token
    API-->>A: redirect to the app with oauth=ok
    Note over API: before each connect the access token is refreshed if it expires within 2 minutes
```

### F7. Mentions and summaries

```mermaid
flowchart TD
    A["GET /webex/mentions or spaces?mentions_only"] --> B["me() cached 1h"]
    B --> C["list spaces (cached, TTL)"]
    C --> D["for each space, bounded concurrency: recent messages (cached)"]
    D --> E{"mentions me?<br/>personId in mentionedPeople,<br/>@all group, or text fallback"}
    E -->|yes| F["include space and messages"]
    E -->|no| G["skip"]
    F --> H["sort by latest mention"]
    S["POST /webex/summaries"] --> T["spaces with activity after cursor"]
    T --> U["messages after cursor"]
    U --> V{"fits one prompt?"}
    V -->|yes| W["LLM summary"]
    V -->|no| X["chunk, summarize each, merge"]
    W --> Y["save summary, then advance cursor"]
    X --> Y
    Y --> Z["return cards, mentions first"]
```

### F7b. Reading a conversation page by page

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Spaces page
    participant API as GET /webex/spaces/id/messages
    participant M as Webex MCP (search-messages)
    U->>UI: click a space in the list
    UI->>API: limit 26, no cursor (page size 25 plus one)
    API->>M: roomId, max 26 (newest first)
    M-->>API: 26 messages
    API-->>UI: 26 messages, oldest first (cached 30 s)
    UI->>UI: 26 returned means an older page exists: drop the oldest, show 25, enable Older
    U->>UI: click Older
    UI->>UI: cursor = created time of the oldest message on screen
    UI->>API: limit 26, before = cursor
    API->>M: roomId, max 26, before cursor
    M-->>API: the 26 messages just below the cursor
    API-->>UI: page 2 (no overlap, no gap)
    U->>UI: click Refresh
    UI->>API: limit 26, fresh = true (skips the cache), back to page 1
```

A page that returns fewer than `limit + 1` messages is the last one (Older is disabled). If the MCP server's message search has no `before` parameter the API answers 501 instead of repeating page 1. Verified on a live Webex server: results come newest first, `max=N` returns the newest N, and `before` continues exactly where the previous page stopped.

### F8. Chat agent loop with confirmation

```mermaid
sequenceDiagram
    actor U as User
    participant UI as Chat page
    participant API as POST /api/chat
    participant AG as agent
    participant L as LLM
    participant M as MCPClientManager
    U->>UI: message
    UI->>API: history + message
    API->>AG: chat()
    AG->>AG: tools = enabled and ready MCPs, minus disabled tools, names plugin__tool
    loop up to 8 steps
        AG->>L: messages + tools
        L-->>AG: text or tool calls
        alt tool calls include write or unknown tools
            AG-->>UI: needs_confirmation (pending calls)
            U->>UI: Approve or Deny
            UI->>API: history + approve
        end
        AG->>M: call_tool (timeout, result truncated)
        M-->>AG: result
        AG->>L: tool results (treated as untrusted data)
    end
    AG-->>UI: final text and updated history
```

### F9. Credential store: read path and switching

```mermaid
flowchart TD
    subgraph read["Normal read or write"]
        R1["registry / oauth / settings need a secret"] --> R2["secret_store.get(ref)"]
        R2 --> R3{"active store"}
        R3 -->|vault| R4["HTTPS to Vault KV v2<br/>token from env, CA verified"]
        R3 -->|database| R5["Fernet blob in Postgres"]
    end
    subgraph sw["Switch store from the UI"]
        S1["PUT /credential-store"] --> S2["resolve settings:<br/>submitted, saved, env, default"]
        S2 --> S3["new.check()<br/>write, read back, delete probe"]
        S3 -->|fails| S9["error, nothing changes"]
        S3 -->|ok| S4{"same store (editing settings)?"}
        S4 -->|yes| S5["copy only missing refs<br/>never delete"]
        S4 -->|no| S6["copy every ref, verify each read-back"]
        S6 -->|mismatch| S9
        S6 --> S7["save selection"]
        S5 --> S7
        S7 --> S8{"remove from old and different store?"}
        S8 -->|yes| S10["delete refs from old store,<br/>delete its saved connection secret"]
        S8 -->|no| S11["done"]
        S10 --> S11
    end
```

### F10. Which store is active at startup

```mermaid
flowchart TD
    A["API starts"] --> B{"selection saved?"}
    B -->|yes| C["use saved store + saved config"]
    B -->|no, fresh or older install| D{"credentials already in the built-in store?"}
    D -->|yes| E["keep built-in store"]
    D -->|no| F["use DEFAULT_CREDENTIAL_STORE (vault)"]
    C --> G["resolve fields: saved, env, default"]
    E --> G
    F --> G
    G --> H{"store can be built?"}
    H -->|yes| I["active"]
    H -->|no, e.g. no token| J["fall back to built-in, log, do not persist"]
    I --> K{"selection was not saved?"}
    K -->|yes| L["persist the choice once<br/>(empty config: keeps following env)"]
    K -->|no| M["done"]
    L --> M
```

### F11. Keys, who holds them, and rotation

```mermaid
flowchart LR
    subgraph keychain["OS keychain (host)"]
        k1["app-secret-key"]
        k2["jwt-secret"]
        k3["vault-unseal-key"]
        k4["vault-root-token"]
        k5["vault-app-token"]
    end
    k1 -->|env| api["api"]
    k2 -->|env| api
    k5 -->|env VAULT_TOKEN| api
    k3 -->|vault-unseal.sh| vault["vault"]
    k4 -->|admin and rotation only| vault
    api -->|encrypts built-in blobs| pg[("postgres")]
    api -->|signs login tokens| jwt["JWTs"]
    api -->|"reads and writes credentials"| vault
    api -->|"renew-self every 6 h"| vault
```

| Key | Rotate with | Effect |
|---|---|---|
| Vault app token | create a new periodic token, save to keychain, revoke old, `just redeploy api` | none for users |
| Vault root token | `just vault-rotate-root` | none for the app |
| JWT signing key | replace in keychain, redeploy | all users signed out |
| Fernet master key | decrypt-and-re-encrypt migration is **not automated** | see 9 |

---

## 6. Security design

### 6.1 Authentication and authorization

* Passwords: minimum 10 characters, Argon2. Login does a constant-work check even when the user does not exist. Lockout after 5 failures per email for 15 minutes (Redis).
* Tokens: HS256 JWTs with issuer check and required claims. Access token (default 15 min). Refresh JWT (session, default 8 h) recorded in `refresh_tokens` so it can be revoked. A refresh token cannot be used as an access token and the reverse.
* Revocation: logout, password change, user disable, role change, and "stay signed in" (old session revoked).
* Roles:

| Capability | admin | user |
|---|---|---|
| Chat, Webex pages, tool calls, own account | yes | yes |
| See plugin configuration and secret names | yes | no (hidden) |
| Add, edit, remove MCPs, OAuth sign-in, catalog | yes | no |
| Settings, credential store, users | yes | no |

* The last active admin cannot be demoted or disabled.
* Registration: the first account becomes admin. Afterwards self-registration is off unless an admin enables it.

### 6.2 Secrets

* No secret value is ever returned by the API (only names or `has_value`).
* Credentials live in the active credential store (Vault by default). Postgres keeps only names.
* The app's Vault token is restricted to `secret/data/agentic-hub/*` and renews itself.
* Master keys come from the OS keychain. If they are missing the app stops instead of generating new ones.
* Deleting an integration deletes its credentials from the store.

### 6.3 Transport

* nginx terminates TLS 1.2 and 1.3. HTTP only redirects. HSTS is configurable and off by default for `localhost`.
* Vault listens on TLS and the API verifies it against the local CA.
* `api` and `ui` are not published, so there is no plain-HTTP route from outside.
* Security headers: `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, HSTS.
* Postgres and Redis are on the private network only (no TLS on that hop).

### 6.4 Application hardening

| Risk | Mitigation |
|---|---|
| Prompt injection through tool output (Webex, Jira, email) | Tool results labeled untrusted in the system prompt. Write and unknown tools always need explicit approval. |
| Arbitrary command execution via stdio MCPs | Off by default (`allow_stdio_from_ui`). |
| SSRF through MCP or Vault URLs | Link-local addresses rejected. Only admins can set URLs. |
| Brute force | Per-email lockout. Argon2 cost. |
| Stolen refresh cookie | Secure, SameSite=Strict, revocable, short session. Not HttpOnly (see 9). |
| OAuth CSRF and code interception | Single-use state and PKCE. |
| Secrets in git | `.gitignore` covers `.env`, keys, certificates, data directories. |
| Orphaned credentials | Delete and switch flows remove them. |
| Plugin settings used to exfiltrate server secrets (`${APP_SECRET_KEY}` in a header) | `${NAME}` placeholders resolve only from that plugin's own stored secrets. There is no fallback to the process environment. Covered by a test. |

### 6.5 What leaves the system

Verified by listing every outbound call site in the backend (`httpx`, the Anthropic client, the MCP client).
The UI only talks to the API on the private network, and Streamlit usage statistics are off (`gatherUsageStats=false`).
The Swagger UI is self-hosted. There is no CDN, analytics or telemetry in the running app.

| What | Goes to | When | Why |
|---|---|---|---|
| OAuth client ID and secret, authorization code, refresh token | The provider's token endpoint from the plugin config (Webex: `webexapis.com`) | Sign-in and token refresh | OAuth requires it. The user's provider password is typed on the provider's own page and never reaches the app. |
| A plugin's access token or API key | The MCP server URL configured for **that** plugin (the internet if it is remote) | Every call to that MCP | That is how the MCP authenticates. Tokens are sent only to their own plugin's server. |
| LLM API key **and conversation content**: chat messages, tool results (for example Webex message text, Jira issues), summaries | Anthropic (`api.anthropic.com`) | Chat and summaries | The model is remote. This is the largest data flow out of the system. |
| API key and credential sets | The user's Conjur server, if that store is selected | Every credential read or write | That is the store. Vault runs inside the stack. |

Never sent anywhere: user passwords (only Argon2 hashes are stored), the JWT and Fernet keys, the Vault unseal key and root token, and one plugin's secrets to any other plugin's server.

Known gap: all containers share one Docker network that allows outbound traffic, although only `api` needs it. Postgres, Redis, Vault, the proxy and the UI could be put on an internal network with no egress.

---

## 7. Operations and testing

### 7.1 Recipes

| Recipe | Purpose |
|---|---|
| `just keychain-init` | Put the master keys in the keychain (imports existing ones) |
| `just deploy` | Build, create certificates, initialize and unseal Vault, start everything |
| `just validate` | Compose, container health, HTTPS endpoint, redirect, TLS version and certificate check, Postgres, Redis, Vault |
| `just test` | Backend test suite in a container against real Postgres, Redis and a throwaway dev Vault |
| `just test-ui` | UI tests: the real Streamlit pages run in the UI image with Streamlit's test harness and a fake backend |
| `just trust-ca` / `untrust-ca` | Add or remove the local CA in your trust store (asks for confirmation) |
| `just vault-unseal` / `vault-status` / `vault-rotate-root` | Vault operations (see `VAULT.md`) |
| `just openapi` | Export the OpenAPI spec to `docs/openapi.json` |
| `just redeploy <svc>`, `logs`, `ps`, `psql`, `redis-cli`, `cache-clear`, `down`, `nuke` | Day-to-day |

### 7.2 Runbooks

* **First run:** `just keychain-init`, `just deploy`, `just trust-ca`, open `https://localhost:8443`, create the first account (admin).
* **After a Docker or machine restart:** Vault starts sealed, run `just vault-unseal` (or `just up`).
* **Certificate renewal:** `scripts/gen-certs.sh` reissues the server certificate when less than 30 days remain (run by `just deploy`), then `just redeploy proxy`.
* **Backups:** back up the `pgdata` and `vaultdata` volumes **and** the keychain items. Vault data without the unseal key is unrecoverable.

### 7.3 Health and failure modes

| Failure | Behavior |
|---|---|
| Vault sealed or unreachable | Plugins show an error naming the credential store. The rest of the app keeps working. `just vault-unseal` fixes it. |
| Redis down | In-process cache fallback. Login lockout counters are per process until it returns. |
| LLM key missing | Chat and summaries return a clear 503. |
| Keychain keys missing | `just` refuses to start the stack. The app refuses to start without the keys. |
| API redeployed | nginx re-resolves the API through Docker DNS (about 10 seconds), no reload needed. |
| An MCP session dies (server idle timeout, dropped network) | Two layers. (1) The next call reconnects with fresh credentials, with one quick retry, and retries the call once (one reconnect at a time per plugin; tool errors and timeouts are not retried). (2) A background supervisor (`registry.supervise`, every `MCP_SUPERVISOR_INTERVAL` = 30 s) reconnects enabled plugins that are down, with exponential backoff up to 5 minutes, so the status badge heals without any click. It skips healthy, disabled, unconfigured and not-yet-signed-in plugins. |
| A plugin refers to a `${SECRET}` that was never entered | Its status is `error` with "missing secret(s): NAME. Open Integrations > <plugin> and enter them in the Secrets box." (instead of an obscure header error). |
| An MCP server fails | Only that plugin shows an error. |

### 7.4 Test coverage

132 backend tests run by `just test` against real services, plus 21 UI tests run by `just test-ui`:

* Auth: first-admin rule, closed registration, lockout, token type confusion and expiry, refresh and logout revocation, session extension, role enforcement, last-admin guard, password change, open-registration toggle.
* Credential stores: adapter discovery, admin-only access, a brand-new adapter registered at runtime, bad input, Vault migration both ways, bad token rejection, in-place edit never deletes, default selection (Vault from environment, legacy keeps built-in, fallback), token renewal, CA validation.
* Keys: external-key requirement, Fernet round trip.
* Conjur adapter (12 tests) against an in-process **fake** Conjur server: exact request format (login and variable-id encoding, token header, policy append, no `PUT`), token reuse and re-login, wrong key, automatic creation on and off, missing branch, delete and its blanking fallback, probe behavior, input validation, non-JSON variable, and a full switch to Conjur and back through the API (credentials move, the API key is never returned, the saved login is removed on leaving).
* MCP reconnect: connection loss during a call, a session that is not ready, no retry for tool errors or timeouts, a single reconnect for concurrent callers, no reconnect loop, the supervisor's backoff and healing, and a real MCP server process killed under the app (it reconnects on the next call, and the status heals with no call at all).
* Webex paging: a full walk through a 7-message room in pages of 3 (newest page first, no overlap, nothing missing), exact-multiple and empty last pages, cursor and limit validation, cache bypass, and a server without a cursor (501).
* UI (`frontend/tests`, 21 tests): the list shows only Title and Last activity, 50 rows at a time, with Previous/Next across 120 spaces (no overlap, short last page), search resetting to page 1 (including a search that still spans several pages), an out-of-range page, the chat staying open while paging the list, and the full-width layout; the first page is the newest 25 in reading order; walking Older to the end and back; no message on two pages; page size; the `limit + 1` and `before` requests; Refresh; empty rooms; and the plain-text safety rules (hostile text cannot inject links, images, HTML or icons). Each rule was checked by deliberately breaking the code and confirming the tests fail.
* Mentions logic.
* API documentation: valid OpenAPI 3.1, every operation documented, security and error responses declared, no credential fields in responses, Swagger UI served.
* API contract: the real Webex and plugin routes driven through a fake MCP server (shapes, filters, confirmation gates, role visibility).

Verified manually against the running stack: sign-in, reload persistence, expiry prompt (continue, ignore), TLS 1.3 with verified certificate, TLS 1.0 and 1.1 refused, websocket upgrade through nginx, security headers, closed direct ports, Vault TLS-only, API-to-Vault verified TLS, proxy recovery after the API address changed.

---

## 8. Extending the system

| To add | Do this |
|---|---|
| An MCP server (no code) | Integrations > Add MCP. Pick a template or custom. Test, save. It appears in the menu and in chat. |
| A rich integration page | Backend: `integrations/<id>/__init__.py` exposing `integration = Integration(id, menu, router)`. Frontend: `integrations/<id>/__init__.py` exposing `PAGES`. Set the plugin's `adapter` to `<id>`. |
| A credential store | `credential_stores/<id>/__init__.py` exposing `spec = StoreSpec(...)` with a `CredentialStore` subclass and its `StoreField` list. It is discovered and appears in the UI. |
| Single sign-on | Add a provider to `GET /api/auth/config`, a callback that finds or creates the user (`auth_provider`, `external_id`) and calls `issue_tokens()`, and a button in `views/auth.py`. Nothing else changes. |

---

## 9. Limitations and roadmap

### 9.1 Known limitations

* **Webex Mentions at scale is unsolved.** Verified against the live Webex Messaging MCP server (tool definitions and one read-only call, shapes only): `webex-search-spaces` returns `{success, query, count, spaces:[{id, title, type, lastActivity, creatorId, created, ownerId, isPublic, isReadOnly, isLocked}], totalSpaces}` and works through the adapter (736 spaces on the test account). `webex-search-messages` needs a `roomId`, so finding mentions means asking room by room (736 calls is too many); it also has a `mentionedPeople` string parameter whose accepted values (for example `me`) the docs do not say. A workable design is to scan only the most recently active spaces and, if the server accepts `mentionedPeople=me`, filter on the server (not yet tested). Until then the Mentions page, "mentions only" and mention flags answer with a clear 501 (no identity tool), and summaries still work without the flags.
* **Deprecated Streamlit API in use.** The OAuth popup button (`core/oauth_popup.py`) and the API docs page (`views/api_docs.py`) use `st.components.v1`, which Streamlit has marked for removal in favor of `st.iframe`. Streamlit is therefore pinned to the tested version (1.65.0) in `frontend/requirements.txt`. Migrating needs a check in a real browser that the popup window still opens from the new iframe (it needs the iframe sandbox to allow pop-ups), which could not be done in the development environment.
* **Behind a TLS-inspecting proxy the API container cannot reach the LLM.** Observed on a developer network where Docker is routed through a corporate gateway: the certificate the container sees for `api.anthropic.com` is signed by the gateway's CA, which the container does not trust, so chat and summaries fail with `CERTIFICATE_VERIFY_FAILED`. Webex hosts were not inspected and work. The LLM tab now has an "Extra CA certificate" field (paste the company root CA as PEM) used for LLM calls only, plus a switch to turn verification off for diagnosis, and the same network drops some TLS handshakes at random, which is why the OAuth token exchange now retries connection failures (only those: nothing has been sent, so the one-time code is still valid).
* **The Webex pages are not verified against the real Webex MCP server, and one capability cannot work as built.** The official server (`https://mcp.webexapis.com/mcp/webex-messaging`, docs at developer.webex.com/mcp/docs/messaging-mcp-server) publishes 24 tools such as `webex-search-spaces`, `webex-search-messages` and `webex-create-message`. The adapter now recognizes those names (whole-word matching) and only sends arguments a tool declares. But the server has **no tool that returns the current user**, so the adapter cannot learn your person id and the *Mentions* page and mention flags in summaries cannot work until that is solved (for example `GET https://webexapis.com/v1/people/me` with the scope `spark:people_read`, or a server-side `mentionedPeople` value the docs do not explain). The tools' parameter schemas and result shapes are not in the public docs; they are only visible from the live server. **Chat is unaffected**: it uses the server's raw tools directly.
* **Webex MCP prerequisites** (from the official page): the organization's admin must enable the server in Control Hub; the OAuth token must carry `spark:mcp` plus the scopes of the tools used. Whether a normal Webex *Integration* token is accepted, and whether the Webex Developer Beta Program is required, are not stated in the docs reviewed.
* **The Conjur adapter has not been run against a real Conjur.** It was written from the Conjur documentation and tested only against a fake server that encodes the same understanding, so it proves the adapter's own logic, not compatibility. The least certain parts are the policy privileges the login needs (see `conjur/agentic-hub-policy.yml`, review it with your Conjur admin) and delete-by-policy behavior. Conjur Cloud and the JWT, IAM and Kubernetes authenticators are not supported.
* **Shared integrations (D9).** MCP connections and their credentials are workspace-wide, so all users act through the same accounts and see the same Webex data. Per-user connections (own OAuth token and MCP sessions per user) are needed before inviting other people.
* **Single-node infrastructure.** One Vault with file storage, one Postgres, one Redis, one API process. Settings and the credential-store selection are cached in process, so scaling the API to several workers needs a shared reload signal.
* **Vault operations.** Single unseal key held in the keychain, manual unseal after restarts, no auto-unseal. The Vault certificate and the proxy certificate come from a local CA.
* **Master key rotation.** Rotating the Fernet key (used by the built-in store) is not automated.
* **Refresh cookie** is set from JavaScript (Streamlit limitation), so it is not HttpOnly.
* **Schema changes** use `create_all` plus a small `ALTER TABLE` step, not Alembic.
* **Postgres and Redis traffic** is not TLS-encrypted (private network only).
* **Not yet verified against live services:** the Webex OAuth sign-in, a real Webex MCP server, chat and summaries with a real LLM key. These paths are implemented and unit/integration tested with fakes only.

### 9.2 Roadmap

1. Per-user integrations and credentials (user-scoped plugins, tokens and MCP sessions).
2. SSO (OIDC) using the existing provider hooks.
3. Vault auto-unseal (KMS or transit) and HA, certificates from an organizational CA.
4. Alembic migrations.
5. Streaming chat (SSE), a combined Home inbox, rich pages for Jira, GitHub and SonarQube.
6. Audit log of tool calls and admin actions.


## LLM providers (Settings > LLM)

Chat and summaries call the model through `app/core/llm.py`, which delegates to a provider adapter in
`app/llm_providers/` (auto-discovered like credential stores). Conversations are kept in one neutral format
(Anthropic-style `text` / `tool_use` / `tool_result` blocks); each adapter translates to its provider's API.

* **Providers:** `anthropic` (SDK; optional base URL for gateways), `openai` (Chat Completions, `max_completion_tokens`),
  `custom` (any OpenAI-compatible `/chat/completions`: Azure OpenAI v1, Ollama, vLLM, LiteLLM, internal gateways).
* **Per-provider settings** `llm.<provider>.<field>` (key, model, base URL, extra headers, CA certificate, TLS verify),
  so switching provider never sends one provider's key to another. Keys live in the credential store.
* **API:** `GET/PUT /api/llm`, `POST /api/llm/test` (admin; tests unsaved values, a blank key keeps the saved one).
* **Add a provider:** drop a module with a `spec = LLMSpec(...)` into `app/llm_providers/`.

* **Circuit provider:** `app/llm_providers/circuit_provider.py`. Gets an OAuth client-credentials token from the token URL
  (cached until shortly before it expires; refreshed once on a 401), then calls
  `<base>/<deployment>/chat/completions?api-version=<v>` with the token as the `api-key` header and
  `{"appkey": ...}` in the `user` field. Client secret and app key are secret fields (credential store).

## Chat sessions

Chat history is stored per user in `chat_sessions` (`messages` = the neutral history, `pending` = write actions awaiting
approval). `POST /api/chat/sessions/{id}/send` loads the history, runs the agent with the chosen provider and saves the
result only when the model call succeeds. `GET /api/chat/providers` lists the configured providers (default first) for
the picker; the provider can be changed at any time and is remembered per session. Other users' sessions answer 404.
The chat page shows the saved sessions in a left panel (open, delete) with a provider picker and a New chat button.


## Agents, skills and the attention agent

**Intent router (`core/agents.py`).** Every enabled, connected integration is an *agent*: a description the router reads,
general instructions, and its own tools. For each new user message one short model call returns
`{"agents": [...], "skills": [...], "reason": ...}`; the chat loop then runs with only those agents' tools and instructions.
No agent chosen means no tools. If the router fails or returns nonsense the loop falls back to every tool (as before), and an
approval continues with the same agents and skills without a new routing call. Routing can be switched off (`agent_routing`).
The chosen agents are saved per user message in `chat_sessions.routes` and shown as "Handled by ... · Skill: ...".

**Skills (`core/skills.py`).** A skill is a playbook for a kind of task (close issues, create from a reference, summarise a
space for a period, ...). Built-ins live in code; admins edit, disable or add skills in Integrations -> Skills (table `skills`; a
row with a built-in's id overrides it, deleting the row resets it). The router sees only each skill's description; only the
chosen skills' instructions reach the model. A skill is offered only while an integration it applies to is connected.

**Hub-side tools (`core/native_tools.py`).** Tools implemented in the hub and offered next to an integration's MCP tools.
Webex (`integrations/webex/agent_tools.py`): `hub_webex_find_space`, `hub_webex_read_space` (a period, newest-first paging
until the cutoff), `hub_webex_unread` (new since the per-space read marker in `webex_read_markers`; webex has no read state),
`hub_webex_mark_read`, `hub_webex_attention` (mentions via the server's `mentionedPeople=me`, direct messages waiting for a
reply, threads waiting on the user). The user's address is inferred (memberships of recent direct spaces, else the sender that
appears in most of them) or set in `config.agent.my_emails`. Scans run with a time budget and return partial results; transient
Webex errors are retried; failed lookups are not cached.

**Attention agent (`core/attention.py`, `core/attention_collectors.py`).** A background loop (every
`attention_interval_minutes`, default 30; quiet hours; switch `attention_enabled`) runs the *collectors* of the connected
integrations (Jira: assigned, due within 3 days or overdue, flagged, watched and updated; Webex: the attention tool) and keeps
the results in `attention_items`: new, seen, snoozed, done. An item disappears when its cause is gone; done or snoozed items
return only when there is new activity (`signature` changes). A failed source keeps its items. The list is sorted newest
activity first. An optional batched model call writes a one-line reason for new items. The Attention page (admins) shows
status, due date (red breached, orange within a day, green later) and current status for Jira items, with actions; chat answers
"what needs my attention" from the same list through the virtual *Attention agent* (`list_attention`, `scan_now`, `mark_done`,
`snooze`). API: `GET /api/attention`, `/status`, `POST /scan`, `/done`, `/snooze`, `/seen` (admin only).

## Jira Issues page

`integrations/jira` (backend) and `frontend/integrations/jira` (page). Any connected integration that has the Jira search tool
(`jira_search`, the mcp-atlassian tool set) gets an **Issues** entry in the side menu, for administrators only (the Jira login is
the admin's). One bordered card per issue: link, status, priority, due date (red breached, orange within a day, green later), scrum
team (the `Scrum Team` custom field, else `Team`, found by name once and cached), assignee, reporter, description, acceptance
criteria (the `Acceptance Criteria` custom field, else that section of the description) and comments (newest first) with a box to
comment. Views: assigned to me, watching, reported by me, recently updated, custom JQL; plus a text search. An **email** box lists
everything assigned to that person (the email is resolved to an account id first; "include closed" is optional). Every search is
sorted newest activity first. API: `GET /api/jira/issues`, `GET /api/jira/issues/{key}`, `POST /api/jira/issues/{key}/comments`
(needs `confirm: true`). All Jira text is shown as plain text (no markup or HTML). Jira Cloud may report the total as -1; the page then
shows only the number loaded.

## Hardening notes: database password and key files
* **Postgres password:** random, in the OS keychain (`postgres-password`), injected by `scripts/compose.sh` into `POSTGRES_PASSWORD` and the
  API's `DATABASE_URL`. `scripts/postgres-password.sh` sets it on an existing database over the container's trusted local socket (the
  password travels on stdin), checks it from another container (Postgres trusts 127.0.0.1 inside its own container, so only a network
  connection proves anything), checks that the old default is refused, and restores the keychain if any step fails.
* **Key files:** `certs/server/server.key` and `certs/ca/ca.key` are mode 600; `scripts/verify-certs.sh` fails otherwise. Vault copies the
  certificate files into a private in-memory directory at start (see `docker-compose.yml`).

## Guardrail: masking sensitive data before it reaches a model

`app/core/guard.py` sits at the single chokepoint every model call passes (`llm.step`, `llm.complete`: chat, routing, Webex summaries,
attention reasons). Going out and coming back it masks: (1) the exact value of every secret the hub stores (plugin secrets, LLM keys);
(2) credential-looking patterns: GitHub, Slack, AWS, Google, OpenAI/Anthropic and Atlassian tokens, JWTs, private keys, `Authorization:`
headers, `password=`/`secret:`/`api_key=` pairs, passwords inside URLs, Luhn-valid card numbers and US SSNs; optionally email addresses.
Masked values become `[REDACTED:kind]`; the chat shows how many were masked per request. Settings (Admin, General): "Mask sensitive
values before they reach the model" (on) and "Also mask email addresses" (off). Only counts are logged, never values. Limits: free text can
hold sensitive content no pattern recognises, so this lowers the risk and does not remove it; messages are stored unmasked in the database
(behind sign-in), masking applies to what leaves for the model.

### Free text that patterns cannot recognise
Webex messages and Jira descriptions or comments can carry sensitive content no pattern knows. Three controls, all in Admin:
- **Per integration** (Integrations, installed MCP): what the model may see of its content. *strict* (default: secrets, SSH keys, URLs, hosts, IP addresses, usernames, emails and phone numbers); *mask* (the same without emails and phone numbers); *send nothing* (the content is replaced by a notice before it enters a chat, a Webex summary or an
  Attention reason; the integration's own pages still work). The chat says which integrations were withheld. Stored as `model_data` in the
  integration's config.
- **Your own words** (General): project names, customers, internal systems; masked as `[REDACTED:custom]` everywhere.
- **Email masking** (General, on by default): emails reach the model as `[MAIL_1]`; URLs, hosts, IPs and usernames likewise become placeholders (`[URL_1]`, `[HOST_1]`, `[IP_1]`, `[USER_1]`) that the hub swaps back into tool calls and answers locally, so links and hosts keep working. SSH keys, key paths, fingerprints, passwords and tokens are masked for good.

### People's names, and when masking happens
- **Names** (General, "Mask people's names", on by default): the names an integration returns in person fields (assignee, reporter, comment author,
  Webex sender, meeting host and participants, GitHub author) are learned and masked as `[PERSON_1]`, `[PERSON_2]` ... everywhere they appear
  for the model, including in what the user typed. The hub swaps them back into the tool calls and the answer you read. A name in a plain
  sentence that no field names is not recognised. Placeholder numbers follow the order of appearance, so they are identical every time the
  same conversation is sent.
- **Masking happens when the conversation is sent to the model, not when it is stored.** Each stored tool result keeps the real content and
  a `source` (the integration it came from); `guard.prepare` applies that integration's data policy (strict, mask or send nothing) and all
  masking on every send, and removes `source` before the provider sees it. So the stored history never holds placeholders, a later message
  rebuilds exactly the same ones, and a policy change applies to the whole history at once.

## Near-real-time notifications (single user first)
- **Per-source timers.** `attention.run_loop` ticks every 30 s and scans each integration when *its* interval has passed: Jira, GitHub and
  Webex Meetings (cheap, `fast=True`) every `attention_fast_interval_minutes` (default 3), the rest (Webex messaging) every
  `attention_interval_minutes` (default 10). Groups run concurrently, so a slow Webex scan never holds up the fast ones.
- **A small question first.** Jira runs one `updated >= -Nm` search, GitHub asks its own notifications API (`github_notifications`, one call);
  only when something changed (or every 15 minutes, because due dates move with the clock) does the full look run. Otherwise the last
  result is reused. Meeting reminders are worked out locally from one list call (a meeting within 15 minutes).
- **The feed.** `_upsert` writes a `notifications` row for every item that is new or has new activity and has priority >= `notify_min_priority`
  (default 50). The first successful scan of a source never notifies (it learns what is there), a burst becomes 8 + one "N more" row.
  `GET /api/notifications?after=<id>` returns what is newer, `?recent=n` the newest, `POST /api/notifications/seen` lowers the badge.
- **Receivers.** The desktop app polls the feed every 30 s with the session it already has (the `hub_rt` cookie → `/api/auth/refresh`), shows
  native notifications (3 at most, then a summary) and sets the dock badge; it remembers the last id, so a restart neither replays nor misses.
  The browser runs a fragment every 30 s: a toast per new item, a bell with the unseen count and a list, and the count in the tab title.
- **Not yet:** push (webhooks) for sub-minute latency, per-user feeds (needs per-user connections), browser notifications while the tab is closed.

## Remi, the voice assistant (browser first)
- **What it is.** A floating button on every page (`views/remi.py`, mounted in the app shell, a fragment) with a popup panel and an animated face
  (`components/remi/`: `core.js` the wake word and state machine, `avatar.js` + `avatar.css` the expressions, `index.html` the panel).
  Admin → Integrations → General → "Remi voice assistant" switches it on or off for everybody (default on); `/api/auth/config` carries the flag.
- **Listening.** Off until each person ticks "Listen for Hey Remi" in the panel (remembered per browser). Then the browser's own speech
  recognition listens for "remi", "hey remi", "hi remi", "ok remi". Heard alone: Remi says "Hi <first name>, how can I help you?" and listens
  for one question. Heard with a question ("Hey Remi, what is on my plate"): straight to the answer. After an answer it listens a few seconds
  for a follow-up without the wake word. "Cancel", "never mind" and "stop" end it. The panel also has a text box and Stop.
- **Answering.** The question goes to the same assistant and conversation as the AI Assistant screen (`POST /api/chat/sessions/{id}/send` with
  `voice: true`, which adds a "three short plain sentences" instruction to the system prompt). The same routing, masking and approval rules
  apply. The answer is shown in the panel (markdown symbols removed) and read aloud (links, tables and code dropped, kept short).
  **A change is never approved by voice**: Remi says what it needs approved and asks for a click on screen.
- **The face.** One vector character, ten expressions: idle, greeting, listening, thinking, speaking, happy, confused, alert (needs a
  decision), sad (microphone blocked or unsupported), sleep (listening off). It pops in when Remi wakes, and a small copy sits on the button.
  `components/remi/index.html?gallery=1` shows all of them. Reduced-motion settings give a still face.
- **Privacy.** While listening is on, Chrome and Edge send the audio they hear to the browser maker's speech service. The panel says so.
  Nothing is recorded or stored by the hub; only the recognised text reaches the assistant (and is masked like any message).
- **Not yet.** The desktop app (Electron has no built-in speech recognition: typing in the panel works there), an offline wake word and
  recogniser, voice approval, and other languages (the language is a parameter, English for now).
