#!/usr/bin/env bash
# Give the database a strong random password that lives only in the OS keychain (account "postgres-password"), and apply it to the
# database that already exists. `scripts/compose.sh` then passes it to Postgres and to the API at start. Nothing is written to a file.
#   scripts/postgres-password.sh            create it if missing (does nothing when it is already there)
#   scripts/postgres-password.sh --rotate   replace it with a new one
# Safe order: the new password is set on the database over its trusted local socket, checked over the network, and only then kept;
# if any step fails, the keychain is put back as it was.
set -euo pipefail
cd "$(dirname "$0")/.."
source scripts/keychain.sh
rotate=0; [ "${1:-}" = "--rotate" ] && rotate=1
if kc_has postgres-password && [ "$rotate" = 0 ]; then echo "keychain: postgres-password already present"; exit 0; fi

prev="$(kc_get postgres-password)"
new="$(gen_hex_secret)"
rollback() { if [ -n "$prev" ]; then kc_set postgres-password "$prev"; else kc_delete postgres-password; fi; echo "postgres-password: failed, the keychain was put back as it was" >&2; }
trap rollback ERR

# an existing database volume that is not running: start just the database so the password can be set on it
if docker volume inspect agentic-hub_pgdata >/dev/null 2>&1 && ! docker compose ps --status running postgres 2>/dev/null | grep -q postgres; then
  docker compose up -d --wait postgres >/dev/null
fi

kc_set postgres-password "$new"   # kept first, so the new value can never be lost
if docker compose ps --status running postgres 2>/dev/null | grep -q postgres; then
  # inside the container the local socket is trusted, so no old password is needed; the new one travels on stdin, not on a command line
  printf "ALTER USER hub PASSWORD '%s';\n" "$new" | docker compose exec -T postgres psql -U hub -d hub -v ON_ERROR_STOP=1 -q
  # Postgres trusts connections from 127.0.0.1 inside its own container, so the real test goes through the container's network name,
  # the way the API connects: the new password must work and the old default must be refused.
  export PGPASSWORD="$new"
  docker compose exec -T -e PGPASSWORD postgres psql -h postgres -U hub -d hub -tAc "select 1" >/dev/null
  if PGPASSWORD=hub docker compose exec -T -e PGPASSWORD postgres psql -h postgres -U hub -d hub -tAc "select 1" >/dev/null 2>&1; then
    echo "postgres-password: WARNING the old default password still works" >&2
  else
    echo "postgres-password: the old default password is now rejected"
  fi
  unset PGPASSWORD
  echo "postgres-password: set on the running database. Now run: just deploy   (the API and Postgres restart with it)"
else
  echo "postgres-password: stored in the keychain; the database will be created with it on first start. Now run: just deploy"
fi
trap - ERR
