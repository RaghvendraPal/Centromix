# Centromix

Centromix brings what is about to need you to one place, and its voice assistant, **Remi** (REM-ee, as in "remind me"), tells you out loud.

One centralized app instead of many: Streamlit UI + FastAPI backend + **pluggable MCP servers**
(Webex by default; Jira/Atlassian, GitHub, SonarQube, Webex Meetings, Email, Circuit via the UI).
Full design (HLD/LLD/flows): [docs/DESIGN.md](docs/DESIGN.md). HTTPS and certificates (generate, renew, verify): [docs/CERTIFICATES.md](docs/CERTIFICATES.md).

## Quick start (all services run in Docker, driven by `just`)
```bash
just deploy      # build images + start postgres, redis, api, ui and wait until healthy
just validate    # compose check, container health, API/UI endpoints, Postgres/Redis ping
just test        # backend tests in a container
just test-ui     # UI tests (real Streamlit pages, fake backend) in the UI image
```
UI http://localhost:8501 · API docs http://localhost:8000/docs.
**No .env is needed.** Open **Admin -> Integrations -> LLM** to choose the model provider (Anthropic, OpenAI or any OpenAI-compatible server) and **General** for URLs,
then configure Webex (OAuth client ID/secret, MCP URL) and any other MCP from the same page. `.env` is only
for optional infra overrides (ports, DB password).
Other recipes: `just build`, `up`, `down`, `redeploy <svc>`, `logs [svc]`, `ps`, `psql`, `redis-cli`,
`cache-clear`, `nuke` (run `just` to list). Postgres stores plugins/cursors/summaries; Redis caches
Webex data, the current user and OAuth state (the app falls back to in-process cache if Redis is down).
Stdio MCPs need their runtime (npx/uvx/docker) inside the api image, so prefer remote HTTP/SSE MCPs.

## Windows desktop installer (no Docker)
The single-user desktop edition bundles the API and UI in a dedicated window, uses local SQLite, and stores its data under the current Windows user's app-data folder. Build requirements and steps are in [desktop/README.md](desktop/README.md); run `.\desktop\build-windows.ps1` from PowerShell at the repository root.

Webex (user OAuth): in the UI, Add/Edit Webex and enter the OAuth client ID/secret. Register an Integration at developer.webex.com with redirect URI
`http://localhost:8000/api/oauth/callback` and scopes `spark:messages_read spark:messages_write
spark:rooms_read spark:people_read`, then **Admin -> Integrations -> Webex -> OAuth sign-in**.

## Credential store (Vault by default) and the OS keychain
- **Default store: HashiCorp Vault**, running in the stack with persistent storage. `just deploy` initializes it on
  the first run, unseals it, and creates a restricted app token. Vault's unseal key, root token and the app token
  live in your **OS keychain** (macOS Keychain / Linux Secret Service), never in files or `.env`.
  The two app master keys (encryption + JWT signing) are also in the keychain and are injected as environment
  variables by `scripts/compose.sh`; if they are missing the app refuses to start rather than create new ones.
- **Pick a different store in the UI:** Integrations -> Credential store. Stores are pluggable adapters
  (`backend/app/credential_stores/<id>/`, auto-discovered; the form is built from the fields each adapter declares).
  Switching copies and verifies existing credentials first. Built in: HashiCorp Vault (default), CyberArk Conjur, and an
  encrypted-database store (fallback / no-Vault setups).
- **Conjur:** no Conjur ships with the stack. Choose *CyberArk Conjur* under Integrations -> Credential store and enter
  your Conjur URL, account, login (e.g. `host/agentic-hub-app`) and API key; `create_variables` lets the app declare
  its variables, otherwise your admins pre-create them. An example admin policy is in `conjur/agentic-hub-policy.yml`.
  Note: this adapter is tested against a fake Conjur only, not a real server (see docs/DESIGN.md 9.1).
- **First run:** `just keychain-init`, then `just deploy`. After a Docker/machine restart Vault comes back sealed:
  `just vault-unseal`. More: `just vault-status`, `just vault-rotate-root`, and the operator notes in `VAULT.md`
  (local file, git-ignored).
- Upgrading an install that already has credentials in the encrypted database keeps using it (nothing disappears);
  you can then move to Vault from the UI.

## Webex MCP (what it needs)
Server `https://mcp.webexapis.com/mcp/webex-messaging` (pre-filled for new installs). Requirements, from the official
docs: a Webex org admin must enable the Messaging MCP server in Control Hub; you need a Webex Integration (client ID and
secret) whose scopes include **`spark:mcp`** (required to connect) plus `spark:messages_read`, `spark:messages_write`,
`spark:rooms_read`; set the redirect URI to `https://localhost:8443/api/oauth/callback`. The server publishes no
"current user" tool, so the Mentions page cannot identify you yet (docs/DESIGN.md 9.1). Chat works with all its tools.
**OAuth sign-in** is one click and opens the provider in a separate popup window; every click starts a fresh sign-in. If
your browser blocks the pop-up, allow pop-ups for the site (a fallback link appears).

## API documentation (Swagger)
Interactive reference: **API docs** in the side menu (or `https://localhost:8443/docs`). The spec is at
`/openapi.json` and a snapshot is committed in `docs/openapi.json` (`just openapi` refreshes it). Authenticate in
Swagger with `POST /api/auth/login`, copy `access_token`, click **Authorize**. The UI is self-hosted (works offline);
set `API_DOCS_ENABLED=false` to turn it off.

## Sign-in and security
- **First run:** open the UI and use **Create account**. The first account becomes the administrator.
  After that, self-registration is closed unless an admin turns it on (Integrations -> General) or
  creates users (Admin -> Users).
- **JWT auth:** Argon2 password hashes; short-lived access token (default 15 min, refreshed silently) and a
  revocable session token (default 8 h). Login lockout after 5 failures (Redis). Sign-out, password change,
  user disable and role change revoke sessions immediately.
- **Session expiry:** a few minutes before the session ends the UI shows a prompt (and a sidebar countdown)
  with **Stay signed in** / **Sign out**; if ignored, the user is signed out automatically.
- **Roles:** `admin` manages integrations, settings and users. `user` can chat and use Webex and tools.
  Integrations (and their credentials) are workspace-wide, so everyone shares the same connected accounts.
- **SSO later:** `users` already has `auth_provider` / `external_id`, `/api/auth/config` lists providers and the
  login page has a slot for SSO buttons. An SSO callback only needs to find/create the user and call
  `issue_tokens()`; nothing else changes.
- The refresh token lives in a browser cookie set from JavaScript (a Streamlit limitation), so it is not
  HttpOnly. It is SameSite=Strict and revocable. Terminate TLS in front of the UI in production.

## Structure (modular)
```
backend/app/
  core/          platform: config, db, models, secrets (Fernet), oauth, mcp_model (common MCP model),
                 mcp_manager (sessions), registry (plugins + menu), agent (chat loop), llm
  api/           platform routes: /plugins, /catalog, /oauth, /chat
  integrations/  drop-in packages, auto-discovered; each exposes `integration` (router + menu)
    base.py        Integration contract + MessagingAdapter protocol
    webex/         adapter, mentions, summarizer, models, router
frontend/
  core/          api client, navigation (menu = f(plugged-in MCPs)), integration discovery
  views/         platform pages: chat, settings (add/test/edit/remove MCPs), generic_tools
  integrations/  drop-in page packages, e.g. webex/ (PAGES = {...})
plugins/catalog.yaml   templates that pre-fill the "Add MCP" form
```

## Add an MCP (no code)
Admin -> Integrations -> Add MCP -> pick template or Custom -> Test connection -> Save & enable.
It gets a menu entry (generic Tools page), is available to chat, and disappears from the menu when
removed/disabled. Config is the typed `MCPServerConfig` (transport, url/command, headers, env, auth).

## Add a rich integration (code)
1. `backend/app/integrations/<id>/__init__.py` exposing `integration = Integration(id, menu, router)`.
2. `frontend/integrations/<id>/__init__.py` exposing `PAGES = {page_key: callable}`.
3. Set the plugin's `adapter` to `<id>`. Nothing in core changes.

## Voice assistant (Remi)
Remi answers to "Hey Remi" and speaks answers aloud. Speech is recognised on the device and never leaves it; the engine and model are **not** in this repo: you mount them from `~/.agentic-hub/remi-vendor` with `just up-voice`. Steps, files, the mount path and troubleshooting: [docs/VOICE.md](docs/VOICE.md).

## Safety
Secrets are encrypted at rest and never returned by the API. Write tools (unknown or non-read-only)
need explicit confirmation in chat, Tools pages and the Webex send form. stdio MCPs from the UI are
off unless `ALLOW_STDIO_FROM_UI=true`. Tool output is treated as untrusted.

## Status
Done: plugin registry, UI-driven MCP config, OAuth, Webex spaces/mentions/summaries/send, chat agent.
Not verified: a live Webex MCP and live LLM calls (no credentials here). Verify the Webex MCP tool
names; pin them in the plugin config `tool_map` if keyword matching picks the wrong ones.

## Agents, skills and attention
The AI Assistant routes each message to the integrations (agents) it needs and follows ready-made playbooks (skills); both are
visible in the chat and the skills are editable under **Admin -> Integrations -> Skills**. An always-on **Attention** agent
(side menu, admins) scans Jira and Webex in the background and keeps the list of what needs you, newest first. Settings
(interval, quiet hours, AI wording) are under **General**. Webex needs the user's address for "waiting for your reply": it is
inferred, or set `agent.my_emails` in the Webex integration's Advanced config JSON.

Scan warnings identify each failed integration by its full installed name and ID; cards and source filters keep shorter
names. A connection marked **ready** has initialized MCP and listed tools, but individual tool calls can still be denied.
If Atlassian reports "You don't have permission to connect via API token", disable unused token-based Jira connections
under **Admin -> Integrations -> Installed** and keep the authorized OAuth connection, then click **Scan now**. Signing in
with OAuth does not change other installed connections. Alternatively, ask the Atlassian organization admin to enable
Rovo MCP API-token authentication. See [Atlassian's authentication guide](https://developer.atlassian.com/cloud/rovo-mcp/guides/configuring-authentication-via-api-token/).

For hosted Atlassian MCP connections, **Jira site URL or cloud ID for Attention and chat** also supplies chat tools'
`cloudId` locally when the assistant omits it. The model sees that a configured default is available, not the site value.
An explicitly supplied `cloudId` takes precedence. Issue summaries should use Jira MCP tools directly rather than fetch
browser `/browse/` URLs or require resource discovery for the configured site. This does not grant additional permissions;
the OAuth account must still have access to the site and issue.

### APM package and hackathon submission

An **agent** is a specialist with a role, instructions and tools (for example the Jira agent). A **skill** is a reusable
playbook for a particular request (for example finding issues needing attention). MCP servers supply the tools and data;
the package does not itself connect to Jira or Webex.

The root `apm.yml` and `.apm/` are the source package. `.apm/agents/` contains the five specialist presets plus the
generic integration agent; `.apm/skills/` contains the 17 existing built-in playbooks. Centromix reads these files on
startup; edits require restarting the backend, or rebuilding the Windows installer for a packaged installation. The
Windows installer bundles the files. A missing or malformed required definition fails startup rather than silently
discarding a built-in. Keep the existing IDs and `centromix-*` metadata: they support routing and compatibility with
existing database overrides. Adding a new agent to the runtime also requires registering its routing match in
`backend/app/core/agents.py`. The Skills UI's database overrides and custom skills are separate from these files and
still take precedence; they are not automatically exported to APM.

For distribution, install [APM on Windows](https://microsoft.github.io/apm/getting-started/installation/), then run
`apm install --target copilot` and `apm audit` from the repository root. Review generated files and commit `apm.yml`,
`.apm/`, and `apm.lock.yaml` when generated. Push the repository and a version-matching Git tag; consumers can install
`OWNER/REPOSITORY#v0.1.0`. APM output for other assistants provides instructions only: Centromix-specific tool names
such as `hub_webex_*` require compatible tools in that environment. APM does not install Centromix, its MCP connections
or credentials. Do not commit credentials, user data or customer issue content. Follow the actual hackathon rules if
they specify a different submission format.

## Jira Issues page
With the Jira tool set connected (for example *Jira & Confluence (full tool set)*), admins get **Issues** and **Assigned** in that
integration's side menu. Issues shows every view (assigned, watching, reported, recently updated, custom JQL) with a switcher, a
comment box, and an email box to list the issues assigned to someone else; Assigned is a shortcut straight to "assigned to me". Both
show a card per issue with link, status, due date, scrum team, people, description, acceptance criteria and comments.

## Database password
Postgres does not use a default password: `just keychain-init` (or `just postgres-password`) creates a random one in the OS keychain
(account `postgres-password`) and applies it to the existing database; `scripts/compose.sh` passes it to Postgres and the API at start.
`just postgres-password --rotate` replaces it (then `just deploy`). It is never written to a file or `.env`. Postgres is also not
published outside Docker.

## How it works (in-app)

The side menu has **Resources → How it works**: the app concept and 25 diagrams, each explained in bullets. The pages are static.
Sources: `frontend/content/diagrams/*.mmd` (Mermaid) and `frontend/content/about.py` (text). After changing either, run
`python3 scripts/render_diagrams.py` to refresh `frontend/static/diagrams/*.svg`, then `just redeploy ui`. Update them only when a feature changes.
