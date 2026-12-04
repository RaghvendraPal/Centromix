#!/usr/bin/env bash
# Verify the stack's TLS setup. Read-only: it never changes a file or a container.
#   scripts/verify-certs.sh               files + what the running stack really serves + whether your Mac trusts the CA
#   scripts/verify-certs.sh --files-only  only the certificate files (no network, no Docker)
# Exit code 0 = every check passed, 1 = something failed.
set -uo pipefail
cd "$(dirname "$0")/.."
CA=certs/ca/ca.crt; CAKEY=certs/ca/ca.key; CRT=certs/server/server.crt; KEY=certs/server/server.key
HTTPS_PORT="${HTTPS_PORT:-8443}"; HTTP_PORT="${HTTP_PORT:-8080}"; LIVE=1; [ "${1:-}" = "--files-only" ] && LIVE=0
fails=0; warns=0
ok()   { printf "  \033[32mPASS\033[0m  %s\n" "$1"; }
bad()  { printf "  \033[31mFAIL\033[0m  %s\n" "$1"; [ -n "${2:-}" ] && printf "        fix: %s\n" "$2"; fails=$((fails+1)); }
warn() { printf "  \033[33mWARN\033[0m  %s\n" "$1"; warns=$((warns+1)); }
need() { command -v "$1" >/dev/null 2>&1 || { echo "this check needs '$1'"; exit 2; }; }
need openssl
days_left() { local end; end=$(openssl x509 -noout -enddate -in "$1" | cut -d= -f2); if date -j >/dev/null 2>&1; then e=$(date -j -f "%b %e %T %Y %Z" "$end" +%s); else e=$(date -d "$end" +%s); fi; echo $(( (e - $(date +%s)) / 86400 )); }

echo "1. Files"
for f in "$CA" "$CRT" "$KEY" certs/server/ca.crt; do [ -s "$f" ] && ok "$f exists" || bad "$f is missing" "just certs"; done
[ -s "$CA" ] && [ -s "$CRT" ] && [ -s "$KEY" ] || { echo; echo "Cannot go on without the files."; exit 1; }
cmp -s "$CA" certs/server/ca.crt && ok "certs/server/ca.crt is the same CA certificate as certs/ca/ca.crt" || bad "certs/server/ca.crt differs from certs/ca/ca.crt" "just certs-renew"
[ -f "$CAKEY" ] && ok "CA private key is kept outside what containers mount (certs/ca, mode $(stat -f %Lp certs/ca 2>/dev/null || stat -c %a certs/ca))" || warn "CA private key not found: you cannot issue new server certificates from this CA"

perm() { stat -f %Lp "$1" 2>/dev/null || stat -c %a "$1"; }
for f in "$KEY" "$CAKEY"; do
  [ -f "$f" ] || continue
  m=$(perm "$f")
  case "$m" in 600|400) ok "$f is readable by its owner only (mode $m)";; *) bad "$f is readable by other users (mode $m)" "chmod 600 $f";; esac
done

echo "2. The CA"
openssl x509 -noout -text -in "$CA" | grep -q "CA:TRUE" && ok "is a certificate authority (CA:TRUE)" || bad "certificate is not marked as a CA"
[ "$(openssl x509 -noout -subject -in "$CA" | sed 's/^subject= *//')" = "$(openssl x509 -noout -issuer -in "$CA" | sed 's/^issuer= *//')" ] && ok "self-signed (a private root)" || warn "not self-signed (an intermediate or an externally issued CA)"
openssl x509 -checkend 0 -noout -in "$CA" >/dev/null && ok "valid, $(days_left "$CA") days left" || bad "has EXPIRED" "just certs-reset"

echo "3. The server certificate"
openssl x509 -checkend 0 -noout -in "$CRT" >/dev/null && ok "valid, $(days_left "$CRT") days left" || bad "has EXPIRED" "just certs-renew"
openssl x509 -checkend 2592000 -noout -in "$CRT" >/dev/null && : || warn "expires in under 30 days (just deploy or just certs-renew renews it)"
if openssl verify -CAfile "$CA" "$CRT" >/dev/null 2>&1; then ok "chains to the local CA (openssl verify)"; else bad "does NOT chain to certs/ca/ca.crt" "just certs-renew"; fi
txt=$(openssl x509 -noout -text -in "$CRT")
for name in "DNS:localhost" "IP Address:127.0.0.1" "DNS:vault"; do echo "$txt" | grep -q "$name" && ok "covers $name" || bad "does not cover $name (a browser or client would refuse it)" "just certs-renew"; done
echo "$txt" | grep -q "TLS Web Server Authentication" && ok "allowed for server authentication" || bad "missing the serverAuth key usage"
echo "$txt" | grep -q "CA:FALSE" && ok "is not itself a CA" || warn "basicConstraints CA:FALSE is not set"
echo "$txt" | grep -q "ecdsa-with-SHA256\|sha256WithRSAEncryption" && ok "modern signature ($(echo "$txt" | grep -m1 'Signature Algorithm' | sed 's/.*: *//'))" || warn "unexpected signature algorithm"
a=$(openssl x509 -noout -pubkey -in "$CRT" | openssl sha256 | awk '{print $NF}'); b=$(openssl pkey -pubout -in "$KEY" 2>/dev/null | openssl sha256 | awk '{print $NF}')
[ "$a" = "$b" ] && [ -n "$a" ] && ok "the private key matches the certificate" || bad "the private key does NOT match the certificate" "just certs-renew"
echo "   sha256 fingerprint: $(openssl x509 -noout -fingerprint -sha256 -in "$CRT" | cut -d= -f2)"

if [ "$LIVE" = 1 ]; then
  echo "4. What the running stack serves"
  served=$(echo | openssl s_client -connect "localhost:$HTTPS_PORT" -servername localhost -CAfile "$CA" 2>/dev/null)
  if [ -z "$served" ] || ! echo "$served" | grep -q "BEGIN CERTIFICATE"; then
    warn "nothing answered on https://localhost:$HTTPS_PORT (is the stack up? just deploy)"
  else
    echo "$served" | grep -q "Verify return code: 0" && ok "https://localhost:$HTTPS_PORT verifies against the local CA" || bad "the certificate served on $HTTPS_PORT does not verify against the CA" "just certs-renew"
    live_fp=$(echo "$served" | openssl x509 -noout -fingerprint -sha256 | cut -d= -f2); file_fp=$(openssl x509 -noout -fingerprint -sha256 -in "$CRT" | cut -d= -f2)
    [ "$live_fp" = "$file_fp" ] && ok "the proxy serves the certificate in certs/server (same fingerprint)" || bad "the proxy serves an OLD certificate, not the file on disk" "just certs-renew (reloads the proxy)"
    proto=$(echo "$served" | grep -m1 -E "Protocol *:|New, " | sed 's/^ *//'); [ -n "$proto" ] && echo "   $proto"
    echo "$served" | grep -qE "TLSv1\.[23]" && ok "negotiates TLS 1.2 or 1.3" || warn "could not read the negotiated TLS version"
  fi
  code=$(curl -sS -o /dev/null -w "%{http_code} %{redirect_url}" "http://localhost:$HTTP_PORT/" 2>/dev/null || true)
  case "$code" in 30*"https://"*) ok "http://localhost:$HTTP_PORT redirects to HTTPS";; "") warn "no answer on http://localhost:$HTTP_PORT";; *) bad "http://localhost:$HTTP_PORT answered '$code' instead of redirecting to HTTPS";; esac
  curl -fsS --cacert "$CA" -o /dev/null "https://localhost:$HTTPS_PORT/healthz" 2>/dev/null && ok "the API answers over HTTPS with the local CA (curl --cacert)" || warn "the API did not answer over HTTPS (stack down or still starting)"
  vserved=$(echo | openssl s_client -connect localhost:8200 -servername vault -CAfile "$CA" 2>/dev/null)
  if echo "$vserved" | grep -q "BEGIN CERTIFICATE"; then
    echo "$vserved" | grep -q "Verify return code: 0" && ok "Vault (localhost:8200) verifies against the local CA" || bad "Vault's certificate does not verify against the CA" "just certs-renew (refreshes Vault's copy and reloads it with SIGHUP, no unseal needed)"
    [ "$(echo "$vserved" | openssl x509 -noout -fingerprint -sha256 | cut -d= -f2)" = "$(openssl x509 -noout -fingerprint -sha256 -in "$CRT" | cut -d= -f2)" ] && ok "Vault serves the same certificate as the proxy" || bad "Vault serves an OLD certificate" "just certs-renew"
  else warn "Vault did not answer on localhost:8200"; fi

  echo "5. Does this Mac trust the CA?"
  if [ "$(uname -s)" = "Darwin" ]; then
    if security find-certificate -c "Unified Agentic Hub Local CA" "$HOME/Library/Keychains/login.keychain-db" >/dev/null 2>&1; then
      want=$(openssl x509 -noout -fingerprint -sha1 -in "$CA" | cut -d= -f2 | tr -d :); have=$(security find-certificate -c "Unified Agentic Hub Local CA" -Z "$HOME/Library/Keychains/login.keychain-db" 2>/dev/null | awk '/SHA-1 hash/{print $3}' | head -1)
      [ "$want" = "$have" ] && ok "the current local CA is in your login keychain (browsers will accept https://localhost:$HTTPS_PORT)" || bad "an OLD local CA is in your keychain" "just untrust-ca && just trust-ca"
    else warn "the local CA is not trusted yet: browsers will show a warning" ; echo "        fix: just trust-ca"; fi
  else echo "   (trust check is for macOS; on Linux run: openssl verify -CApath /etc/ssl/certs $CA)"; fi
fi
echo
if [ "$fails" -eq 0 ]; then printf "\033[32mAll checks passed\033[0m (%s warning(s)).\n" "$warns"; else printf "\033[31m%s check(s) failed\033[0m, %s warning(s).\n" "$fails" "$warns"; fi
[ "$fails" -eq 0 ]
