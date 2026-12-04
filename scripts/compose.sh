#!/usr/bin/env bash
# `docker compose` wrapper: loads the master keys from the OS keychain into the environment
# (only for commands that start containers), so no key file has to live in a Docker volume.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=scripts/keychain.sh
source scripts/keychain.sh

case "${1:-}" in
  up|run|restart|create|start)
    APP_SECRET_KEY="$(kc_get app-secret-key)"; JWT_SECRET="$(kc_get jwt-secret)"
    if [ -z "$APP_SECRET_KEY" ] || [ -z "$JWT_SECRET" ]; then
      echo "Master keys are not in the OS keychain yet. Run: just keychain-init" >&2
      exit 1
    fi
    POSTGRES_PASSWORD="$(kc_get postgres-password)"
    if [ -z "$POSTGRES_PASSWORD" ]; then
      echo "The database password is not in the OS keychain yet. Run: just keychain-init" >&2
      exit 1
    fi
    mkdir -p "${GIT_REPOS_DIR:-repos}"   # bind-mount source for the Git MCP (docker would create it as root)
    export APP_SECRET_KEY JWT_SECRET POSTGRES_PASSWORD REQUIRE_EXTERNAL_KEYS=true
    scripts/gen-certs.sh      # local CA + server certificate (no-op if present and valid)
    if [ "${1:-}" = "up" ]; then scripts/vault-bootstrap.sh; fi   # init (first run) + unseal Vault, make the app token
    VAULT_APP_TOKEN="$(kc_get vault-app-token)"; export VAULT_APP_TOKEN
    ;;
esac
exec docker compose "$@"
