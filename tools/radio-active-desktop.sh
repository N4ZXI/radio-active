#!/usr/bin/env bash
# Start Radio-Active if needed, then open it in the default web browser.
set -euo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
cd "$ROOT"

STATE_DIR="$ROOT/cache"
PORT_FILE="$STATE_DIR/desktop-port"
PID_FILE="$STATE_DIR/desktop-server.pid"
LOG="$STATE_DIR/desktop-launcher.log"
mkdir -p "$STATE_DIR"

if [ -x .venv/bin/python ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="$(command -v python3 || true)"
fi

show_error() {
  local heading="$1"
  local details=""
  if [ -f "$LOG" ]; then
    details="$(tail -n 12 "$LOG" 2>/dev/null || true)"
  fi
  local text="$heading"
  if [ -n "$details" ]; then
    text="$heading"$'\n\n'"$details"
  fi
  if command -v zenity >/dev/null 2>&1; then
    zenity --error --no-markup --title="Radio-Active" --text="$text" 9>&- >/dev/null 2>&1 &
  elif command -v notify-send >/dev/null 2>&1; then
    notify-send -u critical "Radio-Active" "$text" >/dev/null 2>&1 || true
  else
    printf '%s\n' "$text" >&2
  fi
}

if [ -z "$PY" ]; then
  show_error "Radio-Active needs Python 3.10 or newer. Install python3, then try again."
  exit 1
fi

is_radio_active() {
  "$PY" - "$1" <<'PY' >/dev/null 2>&1
import json
import sys
import urllib.request

port = sys.argv[1]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as response:
        status = json.load(response)
    if not isinstance(status, dict) or "app_version" not in status or "connected" not in status:
        raise SystemExit(1)
    with opener.open(f"http://127.0.0.1:{port}/", timeout=1.5) as response:
        page = response.read(8192).decode("utf-8", "replace")
    if "<title>Radio-Active</title>" not in page:
        raise SystemExit(1)
except Exception:
    raise SystemExit(1)
PY
}

open_browser() {
  local url="http://127.0.0.1:$1/"
  if command -v xdg-open >/dev/null 2>&1; then
    nohup xdg-open "$url" 9>&- >>"$LOG" 2>&1 < /dev/null &
  elif command -v gio >/dev/null 2>&1; then
    nohup gio open "$url" 9>&- >>"$LOG" 2>&1 < /dev/null &
  else
    nohup "$PY" -m webbrowser "$url" 9>&- >>"$LOG" 2>&1 < /dev/null &
  fi
}

# Two quick clicks must not start two servers.
if command -v flock >/dev/null 2>&1; then
  exec 9>"$STATE_DIR/desktop-launch.lock"
  flock -w 180 9 || exit 0
fi

# Reuse the server this shortcut started earlier.
if [ -f "$PORT_FILE" ]; then
  saved_port="$(cat "$PORT_FILE" 2>/dev/null || true)"
  case "$saved_port" in
    ''|*[!0-9]*) ;;
    *)
      if is_radio_active "$saved_port"; then
        open_browser "$saved_port"
        exit 0
      fi
      ;;
  esac
fi

# Reuse a Radio-Active server that is already on the default port.
if is_radio_active 8765; then
  printf '%s\n' 8765 > "$PORT_FILE"
  open_browser 8765
  exit 0
fi

# Port 8765 may belong to another app. Pick the first free port for Radio-Active.
PORT="$("$PY" - <<'PY'
import socket

for port in range(8765, 8800):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        # Match Flask: a port with only old connections in TIME_WAIT is free.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", port))
    except OSError:
        continue
    finally:
        sock.close()
    print(port)
    break
else:
    raise SystemExit(1)
PY
)" || true

if [ -z "$PORT" ]; then
  show_error "Radio-Active could not find a free local port between 8765 and 8799."
  exit 1
fi

printf '\n[%s] Starting Radio-Active at http://127.0.0.1:%s/\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$PORT" >> "$LOG"
rm -f "$PID_FILE"
# Start in a separate session so the server stays up after this launcher exits.
if command -v setsid >/dev/null 2>&1; then
  setsid bash -c 'echo $$ > "$1"; shift; exec "$@"' _ "$PID_FILE" "$ROOT/run.sh" --port "$PORT" --no-browser 9>&- >>"$LOG" 2>&1 < /dev/null &
else
  nohup bash -c 'echo $$ > "$1"; shift; exec "$@"' _ "$PID_FILE" "$ROOT/run.sh" --port "$PORT" --no-browser 9>&- >>"$LOG" 2>&1 < /dev/null &
fi

server_pid=""
ready=0
for ((i = 0; i < 240; i++)); do
  if is_radio_active "$PORT"; then
    ready=1
    break
  fi
  if [ -z "$server_pid" ]; then
    server_pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  fi
  if [ -n "$server_pid" ] && ! kill -0 "$server_pid" 2>/dev/null; then
    if is_radio_active "$PORT"; then
      ready=1
    fi
    break
  fi
  sleep 0.5
done

if [ "$ready" -ne 1 ]; then
  show_error "Radio-Active did not start. See $LOG for details."
  exit 1
fi

printf '%s\n' "$PORT" > "$PORT_FILE"
if command -v flock >/dev/null 2>&1; then
  flock -u 9 2>/dev/null || true
fi
exec 9>&- 2>/dev/null || true
open_browser "$PORT"
