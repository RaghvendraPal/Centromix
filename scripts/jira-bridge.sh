#!/usr/bin/env bash
# Serves the already-installed mcp-atlassian (Jira + Confluence tools) over local HTTP, 127.0.0.1 only, so the hub
# running in Docker can use it. mcp-atlassian only lists its tools when the server process itself holds credentials, so
# the API token is read from your OS keychain (item "atlassian-api-token", same as your Claude setup) into this
# process only. It is never written to a file, the plugin config or the hub.
# Usage: jira-bridge.sh [start|stop|status|ensure|install-service|uninstall-service|run]  (default: run in foreground)
# `ensure` (run by just deploy/up/restart/redeploy) installs a macOS LaunchAgent so the bridge starts at login and is restarted if it dies.
set -euo pipefail
cd "$(dirname "$0")/.."
USER="${USER:-$(id -un)}"   # launchd does not set USER
JIRA_SITE="${JIRA_SITE:-https://cisco-cxe.atlassian.net}"
JIRA_USER="${JIRA_USER:-maheanan@cisco.com}"
PORT="${PORT:-8765}"
PIDFILE=".jira-bridge.pid"; LOG=".jira-bridge.log"
UVX="${UVX:-$HOME/.local/bin/uvx}"
run() {
  local token
  token="$(security find-generic-password -a "$USER" -s atlassian-api-token -w)" || { echo "keychain item atlassian-api-token not found" >&2; exit 1; }
  export JIRA_URL="$JIRA_SITE" JIRA_USERNAME="$JIRA_USER" JIRA_API_TOKEN="$token"
  export CONFLUENCE_URL="$JIRA_SITE/wiki" CONFLUENCE_USERNAME="$JIRA_USER" CONFLUENCE_API_TOKEN="$token" TOOLSETS="${TOOLSETS:-all}"
  exec "$UVX" --offline mcp-atlassian --transport streamable-http --host 127.0.0.1 --port "$PORT" --path /mcp
}
alive() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }
listening() { nc -z 127.0.0.1 "$PORT" 2>/dev/null; }
# macOS: a LaunchAgent keeps the bridge running (starts at login, restarts if it dies), so the hub always finds it.
LABEL="com.agentic-hub.jira-bridge"; PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"; DOMAIN="gui/$(id -u)"
ROOT="$(pwd)"
loaded() { [ "$(uname -s)" = Darwin ] && launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; }
SVC_DIR="$HOME/.agentic-hub"; SVC_LAUNCHER="$SVC_DIR/jira-bridge-run.sh"; SVC_LOG="$SVC_DIR/jira-bridge.log"
# macOS does not let background services read ~/Documents, ~/Desktop or ~/Downloads (where this project may live), so the service runs a
# small launcher from ~/.agentic-hub. It holds no secret: it reads the API token from the keychain each time it starts.
write_launcher() {
  mkdir -p "$SVC_DIR"
  cat >"$SVC_LAUNCHER" <<SH
#!/bin/bash
set -euo pipefail
token="\$(security find-generic-password -a "\$(id -un)" -s atlassian-api-token -w)" || { echo "keychain item atlassian-api-token not found" >&2; exit 1; }
export JIRA_URL="$JIRA_SITE" JIRA_USERNAME="$JIRA_USER" JIRA_API_TOKEN="\$token"
export CONFLUENCE_URL="$JIRA_SITE/wiki" CONFLUENCE_USERNAME="$JIRA_USER" CONFLUENCE_API_TOKEN="\$token" TOOLSETS="${TOOLSETS:-all}"
exec "$UVX" --offline mcp-atlassian --transport streamable-http --host 127.0.0.1 --port "$PORT" --path /mcp
SH
  chmod 700 "$SVC_LAUNCHER"
}
write_plist() {
  write_launcher
  mkdir -p "$(dirname "$PLIST")"
  cat >"$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array><string>/bin/bash</string><string>$SVC_LAUNCHER</string></array>
  <key>WorkingDirectory</key><string>$SVC_DIR</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>15</integer>
  <key>StandardOutPath</key><string>$SVC_LOG</string>
  <key>StandardErrorPath</key><string>$SVC_LOG</string>
</dict></plist>
PL
}
wait_listening() { for _ in 1 2 3 4 5 6 7 8 9 10; do listening && return 0; sleep 1; done; return 1; }
case "${1:-run}" in
  run) run ;;
  start)
    if alive || listening; then echo "already running on 127.0.0.1:$PORT"; exit 0; fi
    nohup "$0" run >"$LOG" 2>&1 & echo $! >"$PIDFILE"; sleep 3
    alive && echo "running on 127.0.0.1:$PORT (pid $(cat "$PIDFILE"), log $LOG)" || { echo "failed to start, see $LOG" >&2; exit 1; } ;;
  ensure)  # used by `just deploy` / `up` / `restart` / `redeploy`: make sure the bridge is up, and keep it up
    if listening; then echo "jira bridge: running on 127.0.0.1:$PORT"; exit 0; fi
    if [ "$(uname -s)" = Darwin ]; then exec "$0" install-service; fi
    exec "$0" start ;;
  install-service)
    [ "$(uname -s)" = Darwin ] || { echo "the LaunchAgent is macOS only; use 'start' here" >&2; exit 1; }
    alive && { kill "$(cat "$PIDFILE")" 2>/dev/null; rm -f "$PIDFILE"; sleep 1; }   # hand over from a hand-started bridge
    write_plist
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    launchctl kickstart -k "$DOMAIN/$LABEL" >/dev/null 2>&1 || true
    if wait_listening; then echo "jira bridge: service installed and running on 127.0.0.1:$PORT (starts at login, restarts if it stops; log $SVC_LOG)"
    else echo "jira bridge: service installed but not answering yet, see $SVC_LOG" >&2; exit 1; fi ;;
  uninstall-service)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true; rm -f "$PLIST" "$SVC_LAUNCHER"; echo "jira bridge: service removed (it will no longer start by itself)" ;;
  stop)
    if loaded; then launchctl bootout "$DOMAIN/$LABEL" && echo "stopped (service unloaded; 'just up' starts it again)"
    elif alive; then kill "$(cat "$PIDFILE")"; rm -f "$PIDFILE"; echo stopped
    else echo "not running"; fi ;;
  status)
    if loaded; then echo "running as a LaunchAgent ($LABEL)$(listening && echo ', answering on 127.0.0.1:'$PORT || echo ', but not answering yet')"
    elif alive; then echo "running (pid $(cat "$PIDFILE"))"
    elif listening; then echo "running (started elsewhere) on 127.0.0.1:$PORT"
    else echo "not running"; fi ;;
  *) echo "usage: $0 [start|stop|status|ensure|install-service|uninstall-service|run]" >&2; exit 2 ;;
esac
