#!/usr/bin/env bash
# OS keychain helpers: macOS Keychain (`security`) or Linux Secret Service (`secret-tool`).
# Items live under service "agentic-hub". Values are never printed except by `kc_get`.
SERVICE="agentic-hub"

kc_get() {  # kc_get <account> -> value on stdout (empty if missing)
  case "$(uname -s)" in
    Darwin) security find-generic-password -s "$SERVICE" -a "$1" -w 2>/dev/null || true ;;
    Linux)  secret-tool lookup service "$SERVICE" account "$1" 2>/dev/null || true ;;
    *) echo "unsupported OS for keychain" >&2; return 1 ;;
  esac
}

kc_set() {  # kc_set <account> <value>
  case "$(uname -s)" in
    Darwin) security add-generic-password -U -s "$SERVICE" -a "$1" -w "$2" ;;
    Linux)  printf %s "$2" | secret-tool store --label="$SERVICE $1" service "$SERVICE" account "$1" ;;
    *) echo "unsupported OS for keychain" >&2; return 1 ;;
  esac
}

kc_has() { [ -n "$(kc_get "$1")" ]; }

kc_delete() {
  case "$(uname -s)" in
    Darwin) security delete-generic-password -s "$SERVICE" -a "$1" >/dev/null 2>&1 || true ;;
    Linux)  secret-tool clear service "$SERVICE" account "$1" 2>/dev/null || true ;;
  esac
}

# Fernet key = urlsafe-base64 of 32 random bytes (44 chars)
gen_fernet_key() { openssl rand -base64 32 | tr '+/' '-_' | tr -d '\n'; }
gen_hex_secret() { openssl rand -hex 32 | tr -d '\n'; }
