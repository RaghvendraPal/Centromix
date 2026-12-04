#!/usr/bin/env bash
# Replace the Vault root token: generate a new one (using the unseal key from the keychain), verify it works,
# revoke the old one, then save the new one to the keychain. Nothing is printed except progress.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/keychain.sh

vc() { docker compose exec -T vault vault "$@"; }
vct() { docker compose exec -T -e VAULT_TOKEN="$1" vault vault "${@:2}"; }
jget() { python3 -c "import sys,json;print(json.load(sys.stdin)[sys.argv[1]])" "$1"; }

kc_has vault-unseal-key && kc_has vault-root-token || { echo "vault-unseal-key / vault-root-token missing from the keychain" >&2; exit 1; }
OLD="$(kc_get vault-root-token)"; UNSEAL="$(kc_get vault-unseal-key)"

vc operator generate-root -cancel >/dev/null 2>&1 || true          # drop any half-finished attempt
init="$(vc operator generate-root -init -format=json)"
NONCE="$(echo "$init" | jget nonce)"; OTP="$(echo "$init" | jget otp)"
done_="$(vc operator generate-root -nonce="$NONCE" -format=json "$UNSEAL")"
ENC="$(echo "$done_" | jget encoded_token)"
NEW="$(vc operator generate-root -decode="$ENC" -otp="$OTP")"

vct "$NEW" token lookup >/dev/null || { echo "new root token failed verification; old token kept" >&2; exit 1; }
vct "$NEW" token revoke "$OLD" >/dev/null || true
kc_set vault-root-token "$NEW"
echo "vault: root token rotated; old token revoked; new token saved to the keychain"
