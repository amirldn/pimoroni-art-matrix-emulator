#!/usr/bin/env bash
# Copy plugins onto an Art Matrix over USB with mpremote.
#
#   scripts/deploy.sh plugins/planes                 # copy, then soft-reset
#   scripts/deploy.sh plugins/planes plugins/vinyl   # several at once
#   scripts/deploy.sh --dry-run plugins/planes       # show what it would do
#   scripts/deploy.sh --port /dev/cu.usbmodem1101 plugins/planes
#   scripts/deploy.sh --no-reset plugins/planes
#
# Plugins land in /lib/plugins/<folder>/ (vendor/artmatrix/docs/plugins.md).
# The device's own config.json is never overwritten (and checks.json and
# checks/, the emulator's check cases and fixtures, are never copied), so settings saved on
# http://<name>.local survive a redeploy. Afterwards, switch the plugin on from
# that settings page. Close Thonny first: only one program can hold the port.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
MP_UNIX="$REPO/.cache/micropython/ports/unix/build-x64/micropython"
PORT="auto"
RESET=1
DRY=0
PLUGINS=()

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --no-reset) RESET=0; shift ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) PLUGINS+=("$1"); shift ;;
  esac
done
[[ ${#PLUGINS[@]} -gt 0 ]] || { echo "deploy: name at least one plugin folder" >&2; exit 2; }
command -v mpremote >/dev/null || { echo "deploy: needs mpremote (pip install mpremote)" >&2; exit 1; }

fail=0
check() {  # the device's rules, checked before anything is copied
  local dir="$1" name
  name="$(basename "$dir")"
  [[ -f "$dir/__init__.py" ]] || { echo "deploy: $dir has no __init__.py" >&2; fail=1; return; }
  [[ "$name" =~ ^[a-z0-9_]+$ ]] || { echo "deploy: folder '$name' must be lowercase with underscores" >&2; fail=1; }
  if [[ -f "$dir/package.json" ]]; then
    python3 - "$dir/package.json" <<'PY' || fail=1
import json, sys
meta = json.load(open(sys.argv[1]))
for key in ("name", "description", "author", "category", "requires_internet"):
    if key not in meta:
        sys.exit(f"deploy: {sys.argv[1]} lacks '{key}'")
if len(meta["description"]) > 60:
    sys.exit(f"deploy: {sys.argv[1]} description is over 60 characters")
if meta["category"] not in ("Information", "Visualisations", "Scenes", "Interactive", "3D"):
    sys.exit(f"deploy: {sys.argv[1]} category '{meta['category']}' isn't one the device lists")
PY
  else
    echo "deploy: warning: $dir has no package.json (the settings page shows the folder name)" >&2
  fi
  [[ -f "$dir/thumbnail.png" ]] || echo "deploy: warning: $dir has no thumbnail.png" >&2
  # compile every .py with the same MicroPython the emulator uses, so a syntax
  # error is caught here rather than as "plugin turned off" on the device
  if [[ -x "$MP_UNIX" ]]; then
    while IFS= read -r py; do
      "$MP_UNIX" -c "import sys; compile(open(sys.argv[1]).read(), sys.argv[1], 'exec')" "$py" \
        || { echo "deploy: $py doesn't compile" >&2; fail=1; }
    done < <(find "$dir" -name '*.py' -not -path '*/__pycache__/*')
  fi
}

for dir in "${PLUGINS[@]}"; do check "${dir%/}"; done
[[ $fail -eq 0 ]] || exit 1

# One mpremote session for everything: chained with "+", so the board is
# opened once
args=(connect "$PORT")
add() { args+=("$@" +); }
add exec "import os
for d in ('/lib', '/lib/plugins'):
    try:
        os.mkdir(d)
    except OSError:
        pass"
for dir in "${PLUGINS[@]}"; do
  dir="${dir%/}"
  name="$(basename "$dir")"
  while IFS= read -r sub; do
    add exec "import os
try:
    os.mkdir('/lib/plugins/$name${sub#.}')
except OSError:
    pass"
  done < <(cd "$dir" && find . -type d -not -path '*/__pycache__*' -not -path './checks' -not -path './checks/*' | sort)
  while IFS= read -r file; do
    add fs cp "$dir/${file#./}" ":/lib/plugins/$name/${file#./}"
  done < <(cd "$dir" && find . -type f -not -path '*/__pycache__/*' -not -name 'config.json' -not -name 'checks.json' -not -path './checks/*' \
             -not -name '*.pyc' -not -name '.DS_Store' -not -name '.env' -not -name 'secrets*' | sort)
done
if [[ $RESET -eq 1 ]]; then
  args+=(reset)
else
  unset 'args[${#args[@]}-1]'  # drop the trailing "+"
fi

if [[ $DRY -eq 1 ]]; then
  printf 'mpremote'; printf ' %q' "${args[@]}"; printf '\n'
  exit 0
fi
mpremote "${args[@]}"
echo "deploy: done. Switch the plugin on at http://<name>.local if it's new."
