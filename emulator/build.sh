#!/usr/bin/env bash
# Build the emulator: MicroPython's unix port with PicoVector compiled in, at the
# exact commits the Art Matrix firmware pins (vendor/artmatrix/ci/micropython.sh).
set -euo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PINS="$REPO/vendor/artmatrix/ci/micropython.sh"
MP_FLAVOUR=$(sed -n 's/^MICROPYTHON_FLAVOUR="\(.*\)"/\1/p' "$PINS")
MP_VERSION=$(sed -n 's/^MICROPYTHON_VERSION="\(.*\)"/\1/p' "$PINS")
PV_VERSION=$(sed -n 's/^PIMORONI_PICOVECTOR_VERSION="\(.*\)"/\1/p' "$PINS")
MP="$REPO/.cache/micropython"

have=$(git -C "$REPO/vendor/picovector-micropython" rev-parse HEAD)
if [[ "$have" != "$PV_VERSION" ]]; then
  echo "build: vendor/picovector-micropython is at $have but the firmware pins $PV_VERSION" >&2
  echo "       run: git -C vendor/picovector-micropython checkout $PV_VERSION && git submodule update --init --recursive" >&2
  exit 1
fi

if [[ ! -d "$MP/.git" ]]; then
  git init -q "$MP"
  git -C "$MP" remote add origin "https://github.com/$MP_FLAVOUR/micropython"
fi
if [[ "$(git -C "$MP" rev-parse -q --verify HEAD || true)" != "$MP_VERSION" ]]; then
  echo "build: fetching $MP_FLAVOUR/micropython@$MP_VERSION"
  git -C "$MP" fetch -q --depth 1 origin "$MP_VERSION"
  git -C "$MP" checkout -q FETCH_HEAD
fi

# Emulator patches to MicroPython itself (see each file's header)
for patch in "$REPO"/emulator/patches/micropython-*.patch; do
  if git -C "$MP" apply --reverse --check "$patch" 2>/dev/null; then
    continue  # already applied
  fi
  git -C "$MP" apply "$patch"
  echo "build: applied $(basename "$patch")"
done

make -C "$MP/mpy-cross" -j8 >/dev/null
make -C "$MP/ports/unix" submodules >/dev/null
# MICROPY_GC_NO_SCAN and MICROPY_TRACKED_ALLOC: on in the rp2 port
# (ports/rp2/mpconfigport.h) and needed by the bindings; ffi: no libffi needed.
# -Werror off: PicoVector is written for arm-none-eabi with 32-bit float, and
# the unix port's double mp_float_t trips -Wdouble-promotion.
# x86-64, run under Rosetta on Apple Silicon: MicroPython has native emitters
# for x64 but not arm64, and the official plugins lean on @micropython.viper.
# GCREGS_SETJMP: the x64 inline-asm register capture won't build with clang here.
make -C "$MP/ports/unix" -j8 \
  BUILD=build-x64 CC="clang -arch x86_64" CXX="clang++ -arch x86_64" \
  USER_C_MODULES="$REPO/emulator/usermod" \
  FROZEN_MANIFEST="$REPO/emulator/manifest.py" \
  MICROPY_PY_FFI=0 \
  CWARN="-Wall -Wno-unknown-pragmas" \
  CFLAGS_EXTRA="-DMICROPY_GC_NO_SCAN=1 -DMICROPY_TRACKED_ALLOC=1 -DMICROPY_GCREGS_SETJMP=1"
echo "build: $MP/ports/unix/build-x64/micropython"
