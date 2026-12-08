#!/usr/bin/env bash
# Put the scheduler firmware (firmware/README.md) on an Art Matrix over USB,
# or put the stock main.py back.
#
#   firmware/deploy.sh                  # install or update
#   firmware/deploy.sh --restore        # back to stock
#   firmware/deploy.sh --port /dev/cu.usbmodem101
#   firmware/deploy.sh --wifi HOST     # update over Wi-Fi (installed over USB first)
#
# Also installs firmware/devroutes.py and a key (~/.config/artmatrix/devkey,
# the device's /devkey) so firmware/wifi.py can push files, read the log and
# reboot without the cable.
#
# Our main.py is stock v1.0.0's (vendor/artmatrix/firmware/main.py) with
# firmware/main.patch applied. The device's /main.py must be that stock file
# or a copy of ours: anything else (another firmware version, local edits)
# is refused rather than overwritten. The stock file is kept on the device
# as /main.stock.py, so --restore works without this repo.
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
STOCK="$REPO/vendor/artmatrix/firmware/main.py"
PATCH="$REPO/firmware/main.patch"
SCHED="$REPO/firmware/scheduler.py"
DEVROUTES="$REPO/firmware/devroutes.py"
WIFI="$REPO/firmware/wifi.py"
PORT="auto"
RESTORE=0
HOST=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --restore) RESTORE=1; shift ;;
    --wifi) HOST="$2"; shift 2 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "deploy: unknown argument $1" >&2; exit 2 ;;
  esac
done
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mp() { mpremote connect "$PORT" "$@"; }
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }

cp "$STOCK" "$TMP/main.py"
patch -s "$TMP/main.py" "$PATCH"

if [[ -n $HOST ]]; then
  # already ours on the device (only ours has the routes), so no stock check
  w() { python3 "$WIFI" --host "$HOST" "$@"; }
  w push "$SCHED" /lib/scheduler.py
  w push "$DEVROUTES" /lib/devroutes.py
  w push "$TMP/main.py" /main.py
  w reboot
  exit 0
fi

command -v mpremote >/dev/null || { echo "deploy: needs mpremote (pip install mpremote)" >&2; exit 1; }

mp cp :/main.py "$TMP/device.py" >/dev/null
case "$(sha "$TMP/device.py")" in
  "$(sha "$STOCK")") on_device=stock ;;
  "$(sha "$TMP/main.py")") on_device=ours ;;
  *) on_device=other ;;
esac
# an older version of ours: it imports the scheduler, and the stock file it
# replaced is still kept beside it
if [[ $on_device == other ]] && grep -qx "import scheduler" "$TMP/device.py" \
   && mp cp :/main.stock.py "$TMP/kept.py" >/dev/null 2>&1 && [[ "$(sha "$TMP/kept.py")" == "$(sha "$STOCK")" ]]; then
  on_device=ours
fi

if [[ $RESTORE == 1 ]]; then
  if [[ $on_device == stock ]]; then
    echo "deploy: /main.py is already stock"
  else
    # the device's own copy of what it had, in case that wasn't this repo's v1.0.0
    mp cp :/main.stock.py "$TMP/saved.py" >/dev/null || { echo "deploy: no /main.stock.py on the device" >&2; exit 1; }
    mp cp "$TMP/saved.py" :/main.py >/dev/null
    mp rm :/lib/scheduler.py >/dev/null 2>&1 || true
    mp rm :/lib/devroutes.py >/dev/null 2>&1 || true
    mp rm :/devkey >/dev/null 2>&1 || true
    echo "deploy: stock main.py restored"
  fi
  mp reset
  exit 0
fi

case "$on_device" in
  stock) mp cp "$STOCK" :/main.stock.py >/dev/null; echo "deploy: stock main.py kept as /main.stock.py" ;;
  ours) ;;
  other)
    echo "deploy: /main.py on the device is neither stock v1.0.0 nor ours; not touching it." >&2
    echo "        (a firmware update? rebase firmware/main.patch onto its main.py first)" >&2
    exit 1 ;;
esac

KEY="$(python3 "$WIFI" key)"
mp cp "$SCHED" :/lib/scheduler.py + cp "$DEVROUTES" :/lib/devroutes.py + cp "$KEY" :/devkey \
   + cp "$TMP/main.py" :/main.py >/dev/null
echo "deploy: scheduler firmware installed (Wi-Fi key: $KEY); resetting"
# reset, not soft-reset: soft-reset leaves the board at the REPL with main.py stopped
mp reset
