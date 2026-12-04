"""Static text for the "How it works" page. Edit this file (and the .mmd sources, then `python scripts/render_diagrams.py`)
only when a feature or its behaviour changes. Each diagram: id (file stem in content/diagrams), title, summary, bullets."""

OVERVIEW_TITLE = "What Centromix is"
OVERVIEW = [
    "One web app in front of the tools you already use (Webex, Webex Meetings, Jira, GitHub, SonarQube ...). Git integration is coming soon.",
    "Every tool is an **MCP server** you plug in from the Integrations page. No code change and no redeploy: the menu and the assistant's tools follow what is connected.",
    "The **AI Assistant** chats with all connected tools. An **intent router** picks the right specialist agent and playbook (skill) for each message.",
    "**Remi**, the voice assistant, is a floating button on every page: say \"Hey Remi\" (after switching listening on) or type in its panel, and it opens an animated face, asks the AI Assistant and reads the answer aloud. Changes are never approved by voice.",
    "The **Attention** agent scans your tools every 30 minutes and lists what needs you, newest first.",
    "**Reading never needs approval. Anything that changes data shows an approval card first**, in plain words, with every value.",
    "The language model is your choice per chat: Anthropic, OpenAI, Circuit or any OpenAI-compatible server.",
    "Before anything is sent to a language model, secrets, credential-looking values (tokens, keys, passwords, SSH keys, card numbers), emails, IP addresses, URLs, hostnames and people's names are masked; the hub swaps the real values back for you locally, and the chat says how many were masked.",
    "Secrets live in a credential store (Vault by default), master keys in the OS keychain, traffic over HTTPS. Nothing secret is shown back in the UI.",
]

NAME_TITLE = "About the name"
NAME_STORY = [
    "**Centromix** brings Jira, Webex, GitHub and other MCP servers together in one workspace.",
    "The **Attention** agent and notifications help surface items that need you, while approval cards keep you in control of changes.",
    "The voice assistant is **Remi** (REM-ee, as in \"remind me\"): it hears you, asks the tools, and reminds you out loud of what needs you.",
]

CATEGORIES = [
    ("Big picture", ["20-big-picture", "26-solution-layers", "27-backend-interactions", "01-system-context", "02-deployment", "03-components"]),
    ("AI Assistant", ["21-intent-routing-agents-skills", "16-chat-agent-loop", "25-llm-providers", "22-attention-agent", "23-webex-agent-tools"]),
    ("Integrations and pages", ["05-integrations-and-mcp-model", "12-add-mcp-from-ui", "13-webex-oauth-pkce", "14-mentions-and-summaries", "15-read-conversation-paged", "24-jira-and-meetings-pages"]),
    ("Security and access", ["08-request-over-tls", "09-register-sign-in-session", "10-token-refresh-states", "11-token-refresh-sequence", "06-data-model"]),
    ("Operations (admin)", ["04-credential-store-adapters", "07-deploy-and-bootstrap", "17-credential-read-and-switch", "18-active-store-at-startup", "19-keys-and-rotation"]),
]
HAND_DRAWN = {"26-solution-layers", "27-backend-interactions"}  # the SVG is the source; the others are rendered from a .mmd file in content/diagrams
ADMIN_ONLY = {"04-credential-store-adapters", "07-deploy-and-bootstrap", "17-credential-read-and-switch", "18-active-store-at-startup", "19-keys-and-rotation"}

DIAGRAMS = {
    "26-solution-layers": dict(title="Layers of the solution", summary="What each layer is for, from the screen down to the stores.", bullets=[
        "The **thin application layer** is what people touch: the browser UI, the desktop app (Mac and Windows) and Remi voice. It holds no secrets and no business logic.",
        "A **TLS proxy** (nginx) is the only way in: HTTPS only, one entry point for the UI and the API.",
        "The **backend layer** does the work: API routes, sign-in and roles, settings, the AI assistant, agent routing, the language model, guardrails, MCP registration and status, tools and credentials.",
        "The **database layer** (Postgres) keeps settings, chats and notifications. The **credential store layer** (Vault, with master keys in the OS keychain) keeps every credential.",
        "The **MCP servers** (Jira, Webex, GitHub and more) are outside the app. Only the backend talks to them.",
    ]),
    "27-backend-interactions": dict(title="How the backend components interact", summary="All layers, and the numbered path of one chat request through the backend.", bullets=[
        "1 to 3: the API layer hands a chat request to the **AI assistant**, which asks **agent routing** which skills apply and sends the question through **LLM guardrails**, which mask secrets and personal data.",
        "4 and 5: guardrails pass the cleaned request to **LLM inference**; the answer, or a request to use a tool, comes back to the AI assistant.",
        "6 to 8: for a tool, the AI assistant calls **tools management**, which finds the server in **MCP registration** and asks **credential selection** which secret to use. Write actions wait for the user's approval.",
        "9 and 10: credential selection reads the secret through the **credential wrapper** from the credential store. 11: tools management then calls the MCP server.",
        "**MCP status** and MCP registration keep each other up to date, and MCP status checks the servers' health. LLM inference also gets its API key through the credential wrapper.",
        "Green dots mark the modules that save their own data in the database layer: sign-in and roles, settings, the AI assistant and MCP registration.",
    ]),
    "20-big-picture": dict(title="The big picture", summary="Everything the app does, on one page.", bullets=[
        "You use four kinds of screens: the AI Assistant, Attention, the integration pages (spaces, mentions, meetings, Jira) and Admin.",
        "The AI Assistant and Attention both go through **the brain**: intent router, agents, skills and the approval step.",
        "The brain asks a **language model** to think and uses the **plug-in layer** to act. It never talks to a tool directly.",
        "The plug-in layer holds the MCP servers you added in the UI. They call your real tools.",
        "Integration pages and Admin use the plug-in layer directly, without a model.",
        "Safety (sign-in, roles, HTTPS, credentials in Vault) surrounds the brain and the plug-in layer; it is not an optional extra.",
    ]),
    "01-system-context": dict(title="System context", summary="Who and what the app talks to.", bullets=[
        "Users and admins reach the app only over HTTPS.",
        "The app sends questions and tool results to a language model (Anthropic, OpenAI, Circuit or an OpenAI-compatible server).",
        "It reaches tools through MCP over HTTP, SSE or stdio.",
        "Sign-in to Webex and Atlassian uses authorization code + PKCE.",
        "Master keys and the database password come from the host OS keychain and are injected at start.",
        "Credentials are kept in Vault (default), Conjur or the built-in encrypted database, selected in Admin.",
    ]),
    "02-deployment": dict(title="Deployment", summary="The containers and what each one exposes.", bullets=[
        "Only **nginx** is public: 443 for TLS, 80 only redirects to HTTPS.",
        "nginx sends `/` and the websocket to the Streamlit **ui**, and `/api`, `/healthz`, `/docs` to the FastAPI **api**.",
        "The ui talks to the api on the private Docker network; the api uses Postgres, Redis (memory only) and Vault (TLS, verified against the local CA).",
        "`just` and its scripts read the keychain and hand keys to the api as environment variables at start.",
        "The server certificate and key are mounted into nginx and Vault; the api only gets the CA certificate.",
        "Conjur is optional and used only when selected.",
    ]),
    "03-components": dict(title="Components", summary="The main parts of the frontend and backend.", bullets=[
        "Frontend: navigation builds the menu from the connected plugins and your role; `api_client` adds the token and refreshes it.",
        "Backend routers cover auth, users, plugins, settings, LLM, skills, attention, chat and the credential store.",
        "`mcp_manager` runs one task per MCP server with reconnect and retry.",
        "`agent` runs the router, skills, tool loop and approval; it uses the LLM providers and the hub's own tools.",
        "`attention` runs the scan loop and keeps the saved list.",
        "`secret_store` selects the credential store and handles migration; `cache` is Redis with an in-memory fallback.",
    ]),
    "21-intent-routing-agents-skills": dict(title="Intent routing, agents and skills", summary="How a message becomes the right tools and playbook.", bullets=[
        "A short model call reads your message and recent turns and picks agents (Jira, Webex, Attention, GitHub ...) and skills (playbooks).",
        "The model then sees **only those agents' tools**, which keeps answers focused and cheaper.",
        "If routing is off, fails or is unclear, every tool of every integration is offered (the older behaviour).",
        "If no tool is needed it answers directly.",
        "Read-only tools run at once; anything that changes data stops at an approval card. If you deny, the model is told and carries on.",
        "The answer carries a **Handled by** line, saved with the conversation.",
    ]),
    "16-chat-agent-loop": dict(title="Chat and the tool loop", summary="What happens from pressing Send to the saved answer.", bullets=[
        "Your message appears at once with a Thinking... indicator, and is sent with the model you picked.",
        "The backend loads the saved conversation, routes it, then loops up to 10 steps: model, tool calls, results.",
        "Reads run with a timeout and truncated results; results are treated as untrusted data, never as instructions.",
        "A call that changes data pauses the loop and shows an approval card with a plain title and every value.",
        "Approve or Deny returns to the same conversation and the loop continues.",
        "The final answer, route and history are saved; the conversation list is newest first.",
    ]),
    "25-llm-providers": dict(title="Language model providers", summary="Choosing and calling Anthropic, OpenAI, Circuit or a custom server.", bullets=[
        "Admins configure a provider, press Test connection, then Save and use. Fields are kept per provider and keys go to the credential store.",
        "Users pick the model in the chat.",
        "The conversation is kept in one neutral format; each adapter translates it for its provider.",
        "Circuit uses an OAuth token and an `api-key` header; OpenAI and custom servers use chat completions.",
        "Calls use HTTPS with an optional company CA and retry on dropped connections.",
        "Extra tool-call data a provider returns (for example thought signatures) is replayed to that provider only.",
    ]),
    "22-attention-agent": dict(title="The Attention agent", summary="The always-on answer to: what needs my attention?", bullets=[
        "Each source has its own timer: Jira, GitHub and meeting reminders about every 3 minutes (a small check first, the full look only when something changed), Webex messaging about every 10 (quiet hours respected; can be switched off).",
        "The Jira collector finds items assigned to you, due soon or overdue, flagged, watched and recently updated.",
        "The Webex collector finds mentions, direct messages waiting and threads waiting on you.",
        "The GitHub collector finds pull requests waiting for your review, new feedback on pull requests you opened (changes requested rank highest) and replies to your own review comments.",
        "Results merge into a saved list: new, seen, done or snoozed (hidden until new activity), or removed when the cause is gone.",
        "The model can add a one-line reason for new items in one batched call.",
        "If a source fails or Webex pauses us, its older items are kept and the next scan retries.",
        "Something new (or new activity on an item) also becomes a **notification**: a native notification and dock badge in the desktop app, a toast, a bell and the count in the tab title in the browser. A source's first scan never notifies, and a burst is summarised.",
    ]),
    "23-webex-agent-tools": dict(title="Webex hub tools", summary="Why the hub adds its own Webex tools and how they are chosen.", bullets=[
        "Webex has no read state, no date filter and does not say who you are, so the hub supplies these itself.",
        "`find_space` matches a space by name; `read_space` reads newest first until the start of the period.",
        "`unread` lists spaces newer than the hub's read marker, grouped by sender; `mark_read` moves the marker after summarising.",
        "`attention` gathers mentions, direct messages waiting and threads waiting on you.",
        "The model summarises what these tools return.",
    ]),
    "05-integrations-and-mcp-model": dict(title="Integrations and the MCP model", summary="How a plug-in is described, stored and connected.", bullets=[
        "A plugin is a saved MCP server configuration (transport, URL or command, headers, auth) plus its secret names, never the secrets.",
        "`PluginRegistry` creates, updates, enables, deletes and connects plugins.",
        "`MCPClientManager` owns the live connections: connect, call a tool, list tools, test.",
        "An integration adds a menu, a router and hub tools for a specific product, found automatically from the tool names.",
        "Tools can be marked read-only or changing; this decides whether approval is needed.",
    ]),
    "12-add-mcp-from-ui": dict(title="Adding an MCP server from the UI", summary="From a template or a custom form to a working menu.", bullets=[
        "Pick a template or custom, fill the fields, then Test: a dry-run connect that lists the tools.",
        "Save and enable validates the config (stdio is gated, link-local addresses are refused).",
        "Secrets go to the credential store; Postgres keeps only the config and secret names.",
        "The manager connects with the secrets read back from the store.",
        "The menu rebuilds and the assistant gets the new tools on its next message. No redeploy.",
    ]),
    "13-webex-oauth-pkce": dict(title="Webex OAuth sign-in", summary="One click to connect Webex safely.", bullets=[
        "The sign-in opens in a popup and needs an admin session; cross-site requests are refused.",
        "The hub creates a fresh state and PKCE verifier (valid 10 minutes, single use).",
        "After you consent, the callback exchanges the code with the verifier for tokens.",
        "Tokens go to the credential store; the MCP connection is made with them.",
        "The access token is refreshed automatically when it expires within 2 minutes.",
    ]),
    "14-mentions-and-summaries": dict(title="Mentions and summaries", summary="How Webex mentions cards and unread summaries are built.", bullets=[
        "Mentions: 1, 3 or 7 days, or a date range. Only the most recently active group spaces are searched, a few at a time.",
        "If Webex's circuit breaker is open the page stops and says to wait a minute; slow spaces are counted and skipped.",
        "Results are grouped by space as cards, newest first.",
        "Summaries read messages after each space's cursor, chunk large ones, summarise and merge.",
        "The summary is saved first, then the cursor advances.",
    ]),
    "15-read-conversation-paged": dict(title="Reading a conversation page by page", summary="Older/newer paging without overlap or gaps.", bullets=[
        "The page asks for 26 messages to show 25: the extra one proves an older page exists.",
        "Older uses the created time of the oldest message on screen as a cursor.",
        "Pages neither overlap nor skip messages.",
        "Results are cached for 30 seconds; Refresh bypasses the cache and returns to page 1.",
    ]),
    "24-jira-and-meetings-pages": dict(title="Jira Issues and Webex Meetings pages", summary="Card pages built from raw tool results.", bullets=[
        "The page asks the backend, which finds a connected integration with the right tool (`jira_search`, `webex-list-meetings`).",
        "The raw result (rich text, odd date formats) is normalised into readable text and ISO times, newest first.",
        "Jira cards show status, due date (red, orange or green), scrum team, people, acceptance criteria and comments.",
        "Commenting is a change, so it is explicit; the page then reloads the issue.",
        "Meetings show upcoming cards and a past list, in your time zone. Participants and AI summaries load on request.",
        "Accept or decline is not offered: the Webex Meetings server has no such tool.",
        "GitHub has three pages (My repositories, Pull requests, Review comments) built from the hub's GitHub tools. Each connected GitHub server, github.com or Enterprise, gets its own set.",
    ]),
    "08-request-over-tls": dict(title="A request over TLS", summary="What happens between your browser and the app.", bullets=[
        "The browser connects to nginx over TLS 1.2 or 1.3.",
        "nginx proxies pages and the websocket to Streamlit, preserving Host and X-Forwarded-Proto.",
        "Streamlit calls the API on the private network with your bearer token.",
        "Plain HTTP on 8080 is redirected (301) to HTTPS.",
        "The OAuth callback passes through nginx to the API.",
    ]),
    "09-register-sign-in-session": dict(title="Register, sign in, session", summary="Accounts, lockout and tokens.", bullets=[
        "The first user becomes admin; later registration is closed unless an admin allows it.",
        "Five failed sign-ins in 15 minutes lock that email for a while.",
        "Successful sign-in returns an access token and a refresh token; the refresh token id is stored.",
        "The access token stays in session state; the refresh token is kept in the `hub_rt` cookie so a reload keeps you signed in.",
    ]),
    "10-token-refresh-states": dict(title="Session states", summary="When you are signed in, warned and signed out.", bullets=[
        "Active sessions refresh their access token silently near expiry.",
        "A warning appears shortly before the session ends (default 5 minutes).",
        "Stay signed in extends the session with a new token and revokes the old one.",
        "Logout, password change, disabling the user or a role change ends the session immediately.",
    ]),
    "11-token-refresh-sequence": dict(title="Session warning, step by step", summary="How the countdown and Stay signed in work.", bullets=[
        "A small fragment checks every 5 seconds how long is left.",
        "Inside the warning window it shows a countdown and opens a dialog once.",
        "Stay signed in calls the extend endpoint and stores the new tokens.",
        "If time runs out, tokens are cleared and you see a session-expired message.",
    ]),
    "06-data-model": dict(title="Data model", summary="What is stored in Postgres.", bullets=[
        "Users, their sessions (refresh tokens) and chat sessions.",
        "Plugins store configuration and secret **names**, never secret values.",
        "Per-plugin data: space cursors, summaries, Webex read markers and attention items.",
        "Built-in credential store values are Fernet-encrypted blobs; with Vault selected they live in Vault instead.",
        "App settings and skill overrides are kept as rows too.",
    ]),
    "04-credential-store-adapters": dict(title="Credential store adapters", summary="One interface, three stores.", bullets=[
        "Every store implements get, put, delete, check and renew.",
        "Each store describes its own settings fields, so the admin form is generated from them.",
        "Vault (default), Conjur (optional) and the built-in database store are interchangeable.",
        "`check` writes, reads back and deletes a probe before a store is accepted.",
    ]),
    "07-deploy-and-bootstrap": dict(title="Deploy and bootstrap", summary="What `just deploy` does.", bullets=[
        "Reads master keys from the OS keychain (or tells you to run `just keychain-init`).",
        "Creates the CA and server certificate if missing or expiring.",
        "First run: initialises Vault, stores the unseal key, root token and a restricted app token in the keychain, enables KV v2.",
        "Unseals Vault when needed, then starts all services with the keys as environment variables.",
    ]),
    "17-credential-read-and-switch": dict(title="Reading credentials and switching stores", summary="Normal use and the safe switch.", bullets=[
        "Everything asks `secret_store.get(ref)`, which goes to the active store.",
        "Switching tests the new store first; a failure changes nothing.",
        "Moving to a different store copies every secret and verifies each read-back before saving the choice.",
        "Old copies are removed only if you ask.",
    ]),
    "18-active-store-at-startup": dict(title="Choosing the store at startup", summary="Which store is active after a restart.", bullets=[
        "A saved selection wins.",
        "Without one: existing credentials keep the built-in store; a fresh install uses the default (Vault).",
        "If the store cannot be built (for example no token) the app falls back to the built-in store without persisting that.",
        "The first time, the choice is saved once.",
    ]),
    "19-keys-and-rotation": dict(title="Keys and rotation", summary="Who holds which key.", bullets=[
        "The keychain holds the app secret, JWT secret and Vault keys; nothing is stored in the repo.",
        "The api encrypts built-in blobs and signs login tokens with them.",
        "The Vault app token is renewed every 6 hours.",
        "The root token is for admin and rotation only (`just vault-rotate-root`).",
    ]),
}
