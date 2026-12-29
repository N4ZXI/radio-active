#!/usr/bin/env bash
# Build the source archives for a release: dist/radio-active-<version>.zip and .tar.gz
set -euo pipefail
cd "$(dirname "$0")/.."

version=$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' app.py | head -1)
if [ -z "$version" ]; then
  echo "Could not read APP_VERSION from app.py" >&2
  exit 1
fi
name="radio-active-${version}"
out="${1:-dist}"
mkdir -p "$out"
out_abs="$(cd "$out" && pwd)"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/$name"

files=(
  app.py updater.py chirp_bridge.py frequencies.py h3.py layout.py models.py stations.py
  run.sh requirements.txt README.md .gitignore
  static data models tools
)

cp -a "${files[@]}" "$tmp/$name/"
find "$tmp/$name" \( -name '__pycache__' -o -name '*.pyc' -o -name '.DS_Store' \) -prune -exec rm -rf {} +

tar -C "$tmp" -czf "$out_abs/$name.tar.gz" "$name"
(cd "$tmp" && zip -qr "$out_abs/$name.zip" "$name")
echo "Built $out/$name.tar.gz and $out/$name.zip"
