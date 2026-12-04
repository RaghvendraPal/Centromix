#!/usr/bin/env bash
# Put the master keys into the OS keychain. Existing keys already used by the running api container
# are IMPORTED (so data encrypted with them stays readable); otherwise new ones are generated.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/keychain.sh

ensure() {  # ensure <account> <file-in-container> <generator>
  local account="$1" file="$2" gen="$3" val=""
  if kc_has "$account"; then echo "keychain: $account already present"; return; fi
  if docker compose ps --status running api >/dev/null 2>&1; then
    val="$(docker compose exec -T api sh -c "cat /app/.data/$file 2>/dev/null" || true)"
  fi
  if [ -n "$val" ]; then
    kc_set "$account" "$val"; echo "keychain: $account IMPORTED from the running api volume"
  else
    kc_set "$account" "$("$gen")"; echo "keychain: $account generated"
  fi
}

ensure app-secret-key secret.key gen_fernet_key
ensure jwt-secret jwt.key gen_hex_secret
scripts/postgres-password.sh   # a strong random database password (also applied to an existing database)
echo "Done. Now run: just deploy   (then optionally: just purge-key-files)"
