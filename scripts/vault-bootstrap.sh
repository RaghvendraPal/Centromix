#!/usr/bin/env bash
# Make the stack's Vault ready: start it, initialize it on first run, unseal it, and make sure the app has a
# restricted token. Idempotent. Secrets go to the OS keychain only: vault-unseal-key, vault-root-token, vault-app-token.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/keychain.sh

dc() { docker compose "$@"; }
# run the vault CLI inside the container (optionally with a token)
vcli() { local tok="${VT:-}"; if [ -n "$tok" ]; then dc exec -T -e VAULT_TOKEN="$tok" vault vault "$@"; else dc exec -T vault vault "$@"; fi; }
jget() { python3 -c "import sys,json;d=json.load(sys.stdin);print(eval(sys.argv[1]))" "$1"; }

dc up -d --wait vault >/dev/null
status="$(vcli status -format=json 2>/dev/null || true)"   # exits 2 while sealed but still prints JSON

if echo "$status" | grep -q '"initialized": false'; then
  echo "vault: first run, initializing (1 key share; keys go to the OS keychain)"
  out="$(vcli operator init -key-shares=1 -key-threshold=1 -format=json)"
  kc_set vault-unseal-key "$(echo "$out" | jget "d['unseal_keys_b64'][0]")"
  kc_set vault-root-token "$(echo "$out" | jget "d['root_token']")"
  status="$(vcli status -format=json 2>/dev/null || true)"
fi

if echo "$status" | grep -q '"sealed": true'; then
  kc_has vault-unseal-key || { echo "vault is sealed and the unseal key is not in the keychain (item vault-unseal-key)" >&2; exit 1; }
  vcli operator unseal "$(kc_get vault-unseal-key)" >/dev/null
  echo "vault: unsealed"
fi

# one-time configuration + restricted app token (the root token is only used here)
if ! kc_has vault-app-token; then
  kc_has vault-root-token || { echo "no vault-app-token or vault-root-token in the keychain; cannot create an app token" >&2; exit 1; }
  export VT="$(kc_get vault-root-token)"
  vcli secrets list -format=json | grep -q '"secret/"' || vcli secrets enable -path=secret kv-v2 >/dev/null
  dc exec -T -e VAULT_TOKEN="$VT" vault vault policy write agentic-hub - < vault/agentic-hub-policy.hcl >/dev/null
  kc_set vault-app-token "$(vcli token create -policy=agentic-hub -orphan -period=768h -format=json | jget "d['auth']['client_token']")"
  unset VT
  echo "vault: created a restricted app token (policy agentic-hub, periodic, auto-renewed by the app)"
fi
echo "vault: ready"
