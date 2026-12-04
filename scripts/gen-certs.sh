#!/usr/bin/env bash
# Local TLS for the stack: a private CA plus one server certificate (proxy + Vault).
# Idempotent: only creates what is missing, and reissues the server cert if it is expiring soon or the SAN list changed.
# Extra names: CERT_EXTRA_SANS="DNS:hub.example.com,IP:10.0.0.5" scripts/gen-certs.sh
# Layout:  certs/ca/{ca.key,ca.crt}        CA (ca.key is NEVER mounted into containers)
#          certs/server/{server.key,server.crt,ca.crt}   mounted read-only into proxy / vault / api
set -euo pipefail
cd "$(dirname "$0")/.."
CA=certs/ca; SRV=certs/server
SANS="DNS:localhost,DNS:hub.localhost,DNS:vault,IP:127.0.0.1,IP:::1${CERT_EXTRA_SANS:+,$CERT_EXTRA_SANS}"
mkdir -p "$CA" "$SRV"; chmod 700 "$CA"

if [ ! -f "$CA/ca.crt" ] || [ ! -f "$CA/ca.key" ]; then
  umask 077
  openssl ecparam -name prime256v1 -genkey -noout -out "$CA/ca.key"
  openssl req -x509 -new -key "$CA/ca.key" -sha256 -days 3650 -subj "/CN=Unified Agentic Hub Local CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" -out "$CA/ca.crt"
  umask 022
  echo "certs: created local CA (certs/ca/ca.crt)"
fi

need=0
[ -f "$SRV/server.crt" ] && [ -f "$SRV/server.key" ] || need=1
[ "$need" = 0 ] && ! openssl x509 -checkend 2592000 -noout -in "$SRV/server.crt" >/dev/null && need=1   # < 30 days left
[ "$need" = 0 ] && [ "$(cat "$SRV/sans.txt" 2>/dev/null)" != "$SANS" ] && need=1
if [ "$need" = 1 ]; then
  tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
  openssl ecparam -name prime256v1 -genkey -noout -out "$SRV/server.key"
  openssl req -new -key "$SRV/server.key" -subj "/CN=localhost" -out "$tmp/server.csr"
  printf 'subjectAltName=%s\nextendedKeyUsage=serverAuth\nkeyUsage=critical,digitalSignature\nbasicConstraints=CA:FALSE\n' "$SANS" > "$tmp/ext.cnf"
  openssl x509 -req -in "$tmp/server.csr" -CA "$CA/ca.crt" -CAkey "$CA/ca.key" -CAcreateserial -CAserial "$tmp/ca.srl" \
    -days 397 -sha256 -extfile "$tmp/ext.cnf" -out "$SRV/server.crt" >/dev/null 2>&1
  cp "$CA/ca.crt" "$SRV/ca.crt"; printf %s "$SANS" > "$SRV/sans.txt"
  chmod 755 "$SRV"; chmod 644 "$SRV/server.crt" "$SRV/ca.crt" "$SRV/sans.txt"
  chmod 600 "$SRV/server.key"   # owner only. nginx's master process runs as root; Vault copies it to a private in-container file (see docker-compose.yml)
  echo "certs: issued server certificate for: $SANS"
fi
