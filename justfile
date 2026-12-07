# Verge Central: everything runs in Docker. `just` lists recipes.
set dotenv-load := false
compose := "scripts/compose.sh"  # wraps docker compose; loads master keys from the OS keychain
https_port := env_var_or_default("HTTPS_PORT", "8443")
http_port  := env_var_or_default("HTTP_PORT", "8080")
app_url    := "https://localhost:" + https_port
ca         := "certs/ca/ca.crt"

default:
    @just --list

# optional: create .env for infra overrides (ports, DB password). App config is done in the UI.
init:
    @test -f .env && echo ".env exists" || (cp .env.example .env && echo "created .env (optional)")

# build all images
build:
    {{compose}} build

# start (or update) the full stack and wait until healthy
deploy: build
    {{compose}} up -d --wait
    -scripts/jira-bridge.sh ensure
    @echo "App  {{app_url}}   (API docs {{app_url}}/docs)"
    @echo "First visit shows a certificate warning until you trust the local CA: just trust-ca"

# start without rebuilding
up:
    {{compose}} up -d --wait
    -scripts/jira-bridge.sh ensure

# start with the voice assistant's speech engine and model mounted from ~/.agentic-hub/remi-vendor (see docs/VOICE.md)
up-voice: voice-check
    COMPOSE_FILE=docker-compose.yml:docker-compose.local-voice.yml {{compose}} up -d --wait
    -scripts/jira-bridge.sh ensure

# check that the speech engine and model are in the mount folder
voice-check:
    @test -f "$HOME/.agentic-hub/remi-vendor/vosk.js" && test -f "$HOME/.agentic-hub/remi-vendor/model.tar.gz" && echo "voice files found in ~/.agentic-hub/remi-vendor" || (echo "Missing vosk.js and/or model.tar.gz in ~/.agentic-hub/remi-vendor: see docs/VOICE.md" && exit 1)

# stop containers (data kept)
down:
    {{compose}} down
    -scripts/jira-bridge.sh stop

# rebuild + restart a single service, e.g. `just redeploy api`
redeploy service:
    {{compose}} up -d --build --no-deps --wait {{service}}
    -scripts/jira-bridge.sh ensure

restart:
    {{compose}} restart
    -scripts/jira-bridge.sh ensure

# run backend tests in a container (integration tests use a throwaway Postgres DB + Redis db 15)
test:
    {{compose}} --profile dev up -d --wait postgres redis vault-dev
    docker build --target test --build-context plugins=plugins --build-context apm=.apm -t agentic-hub-api:test backend
    @bash -c 'source scripts/keychain.sh; export POSTGRES_PASSWORD="$(kc_get postgres-password)"; docker run --rm --network agentic-hub_default -e TEST_VAULT_ADDR=http://vault-dev:8200 -e POSTGRES_PASSWORD agentic-hub-api:test'

# check compose file, container health, HTTPS endpoints, TLS setup, Postgres/Redis/Vault
validate:
    {{compose}} config -q && echo "compose: ok"
    -@echo "jira bridge: $(scripts/jira-bridge.sh status)"
    {{compose}} ps
    @curl -fsS --cacert {{ca}} {{app_url}}/healthz && echo
    @curl -fsS --cacert {{ca}} -o /dev/null {{app_url}}/_stcore/health && echo "ui via https: ok"
    @curl -sS -o /dev/null -w "http -> https redirect: %{http_code} to %{redirect_url}\n" http://localhost:{{http_port}}/
    @echo | openssl s_client -connect localhost:{{https_port}} -CAfile {{ca}} -brief 2>&1 | grep -E "Protocol version|Verification" | sed 's/^/tls: /'
    @{{compose}} exec -T postgres pg_isready -U hub -d hub
    @{{compose}} exec -T redis redis-cli ping
    @{{compose}} exec -T vault vault status | grep -E "^(Initialized|Sealed)"

ps:
    {{compose}} ps

# follow logs; optionally for one service: `just logs api`
logs service="":
    {{compose}} logs -f --tail=100 {{service}}

# psql shell / redis shell
psql:
    {{compose}} exec postgres psql -U hub -d hub

redis-cli:
    {{compose}} exec redis redis-cli

# flush the Redis cache only
cache-clear:
    {{compose}} exec -T redis redis-cli flushall

# DESTROYS all data (Postgres, secret key); asks first
nuke:
    @read -p "Delete ALL data volumes? type yes: " a && [ "$a" = "yes" ] && {{compose}} down -v || echo aborted

# put master keys (encryption + JWT signing) into the OS keychain; imports existing ones
keychain-init:
    scripts/keychain-init.sh

# Jira/Confluence for the hub via the installed mcp-atlassian (no download), on 127.0.0.1:8765.
jira-bridge-start:
    scripts/jira-bridge.sh start

jira-bridge-stop:
    scripts/jira-bridge.sh stop

# make the bridge start at login and restart if it dies (macOS LaunchAgent); done automatically by deploy/up/restart/redeploy
jira-bridge-install:
    scripts/jira-bridge.sh install-service

# remove the LaunchAgent again (the bridge then only runs when started by `just up` or `jira-bridge-start`)
jira-bridge-uninstall:
    scripts/jira-bridge.sh uninstall-service

jira-bridge-status:
    scripts/jira-bridge.sh status

# give the database a strong random password (kept in the OS keychain); --rotate replaces an existing one
postgres-password *args:
    scripts/postgres-password.sh {{args}}

# show which keychain items exist (never prints values)
keychain-status:
    @bash -c 'source scripts/keychain.sh; for a in app-secret-key jwt-secret postgres-password; do kc_has $a && echo "$a: present" || echo "$a: MISSING"; done'

# delete the now-redundant key files from the api volume (run only after a healthy `just deploy`)
purge-key-files:
    {{compose}} exec -T api sh -c 'rm -f /app/.data/secret.key /app/.data/jwt.key && ls -A /app/.data | wc -l | xargs echo "files left in /app/.data:"'

# initialize (first run) and unseal the stack's Vault; run after a machine/Docker restart if Vault is sealed
vault-unseal:
    scripts/vault-bootstrap.sh

# show Vault state (never prints secrets)
vault-status:
    {{compose}} exec -T vault vault status || true
    @bash -c 'source scripts/keychain.sh; for a in vault-unseal-key vault-root-token vault-app-token; do kc_has $a && echo "$a: present in keychain" || echo "$a: MISSING"; done'

# replace the Vault root token (new one saved to the OS keychain, old one revoked)
vault-rotate-root:
    scripts/vault-rotate-root.sh

# create the local CA + server certificate (also done automatically by `just deploy`)
certs:
    scripts/gen-certs.sh

# check the TLS setup: the files, what the running stack serves, and whether this Mac trusts the CA (read-only)
certs-verify:
    scripts/verify-certs.sh

# issue a NEW server certificate from the same CA (browsers keep trusting it) and reload the proxy and Vault in place
certs-renew:
    rm -f certs/server/server.crt certs/server/server.key certs/server/sans.txt
    scripts/gen-certs.sh
    -{{compose}} exec -T proxy nginx -s reload
    -{{compose}} exec -T vault sh -c 'cp /vault/tls-src/server.crt /vault/tls-src/server.key /vault/tls-src/ca.crt /vault/tls/ && chown vault:vault /vault/tls/* && chmod 600 /vault/tls/server.key'
    -{{compose}} kill -s HUP vault
    scripts/verify-certs.sh

# start over: a brand-new CA AND server certificate. Re-trusts the CA and recreates the containers that mount it (Vault must be unsealed afterwards)
certs-reset:
    -@case "$(uname -s)" in Darwin) security delete-certificate -c "Unified Agentic Hub Local CA" "$HOME/Library/Keychains/login.keychain-db" >/dev/null 2>&1 ;; esac
    rm -rf certs
    scripts/gen-certs.sh
    just trust-ca
    {{compose}} up -d --force-recreate proxy vault api ui
    just vault-unseal
    scripts/verify-certs.sh

# make your browser/OS trust the local CA (asks for your confirmation). Without it you get a certificate warning.
trust-ca: certs
    @case "$(uname -s)" in \
      Darwin) security add-trusted-cert -r trustRoot -k "$HOME/Library/Keychains/login.keychain-db" {{ca}} && echo "Local CA trusted in your login keychain. Restart the browser." ;; \
      Linux)  echo "Run: sudo cp {{ca}} /usr/local/share/ca-certificates/agentic-hub-ca.crt && sudo update-ca-certificates" ;; \
      *) echo "Import {{ca}} into your OS/browser trust store" ;; esac

# remove the local CA from your trust store
untrust-ca:
    @case "$(uname -s)" in \
      Darwin) security delete-certificate -c "Unified Agentic Hub Local CA" "$HOME/Library/Keychains/login.keychain-db" && echo "removed" ;; \
      Linux)  echo "Run: sudo rm /usr/local/share/ca-certificates/agentic-hub-ca.crt && sudo update-ca-certificates --fresh" ;; esac

# export the OpenAPI spec into docs/openapi.json (the live Swagger UI is at /docs and in the app menu: API docs)
openapi:
    {{compose}} exec -T api python -c "import json; from app.main import app; print(json.dumps(app.openapi(), indent=2))" > docs/openapi.json
    @python3 -c "import json; d=json.load(open('docs/openapi.json')); print('docs/openapi.json:', len(d['paths']), 'paths,', sum(len(v) for v in d['paths'].values()), 'operations')"

# UI tests: the real Streamlit pages run with Streamlit's test harness and a fake backend, inside the UI image
test-ui:
    {{compose}} build ui
    docker run --rm -v "{{justfile_directory()}}/frontend/tests:/t:ro" -e PYTHONPATH=/app agentic-hub-ui:local python -W ignore -m unittest discover -s /t -v

# desktop app (Mac and Windows client for a shared hub server): see desktop/README.md
desktop-install:
    cd desktop && npm install --no-audit --no-fund

desktop-test:
    cd desktop && npm test

desktop-run:
    cd desktop && npm start

# unsigned Mac app in desktop/dist
desktop-build:
    cd desktop && npm run dist:mac

desktop-dmg:
    cd desktop && npm run dist:mac:dmg

# the browser-side logic of the Remi voice assistant (wake word, state machine, avatar): fast, no browser needed
test-js:
    cd frontend && node --test tests/js/*.test.js
