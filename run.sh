#!/usr/bin/env bash
# Start Radio-Active.  Extra arguments go to app.py, e.g. --demo.
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "Radio-Active needs Python 3.10 or newer. Install python3, then run ./run.sh again." >&2
  exit 1
fi
if ! python3 -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo "Radio-Active needs Python 3.10 or newer." >&2
  exit 1
fi

# Update the app before it starts. Set RADIO_ACTIVE_NO_UPDATE=1 to skip this.
if [ "${RADIO_ACTIVE_NO_UPDATE:-0}" != "1" ] && [ -f updater.py ]; then
  python3 updater.py || true
fi

if [ ! -x .venv/bin/python ]; then
  if command -v uv >/dev/null 2>&1; then
    uv venv --quiet .venv
  elif ! python3 -m venv .venv; then
    echo "Could not create the Python virtual environment." >&2
    echo "On Debian or Ubuntu, install it with: sudo apt install python3-venv" >&2
    exit 1
  fi
fi

if ! .venv/bin/python -c "import flask, serial, requests" >/dev/null 2>&1; then
  if command -v uv >/dev/null 2>&1; then
    uv pip install --quiet --python .venv/bin/python -r requirements.txt
  else
    .venv/bin/python -m pip install --quiet -r requirements.txt
  fi
fi

exec .venv/bin/python app.py "$@"
