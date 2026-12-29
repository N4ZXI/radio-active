#!/usr/bin/env bash
# Create a Radio-Active shortcut on this user's desktop.
set -euo pipefail

ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
LAUNCHER="$ROOT/tools/radio-active-desktop.sh"
chmod +x "$LAUNCHER" "$ROOT/tools/install_desktop_shortcut.sh"

DESKTOP_DIR=""
if command -v xdg-user-dir >/dev/null 2>&1; then
  DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
fi
if [ -z "$DESKTOP_DIR" ] || [ "$DESKTOP_DIR" = "$HOME" ]; then
  DESKTOP_DIR="$HOME/Desktop"
fi
mkdir -p "$DESKTOP_DIR"
TARGET="$DESKTOP_DIR/Radio-Active.desktop"

cat > "$TARGET" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Radio-Active
GenericName=Radio Programmer
Comment=Start Radio-Active and open it in your web browser
Exec="$LAUNCHER"
Path=$ROOT
Icon=$ROOT/static/radio-active.svg
Terminal=false
Categories=Network;HamRadio;
StartupNotify=true
EOF

chmod +x "$TARGET"
if command -v gio >/dev/null 2>&1; then
  gio set "$TARGET" metadata::trusted true >/dev/null 2>&1 || true
fi

echo "Desktop shortcut created: $TARGET"
