# Emulator runner, executed by the unix-port MicroPython that has PicoVector
# built in. Plays the part of vendor/artmatrix/firmware/main.py's plugin loop:
# import_plugin() / bind() / run_plugin() / start_transition() / draw(), minus
# Wi-Fi, the web server, the splash and the status icon.
#
#   micropython run.py ROOT FRAME_FD FPS VIRTUAL MAX_FRAMES DELAY EPOCH_OFFSET SLOWDOWN name...
#
# ROOT is a directory laid out like the device filesystem (host/amx.py builds
# it); it's mounted as "/" so plugins see /lib/plugins, /rom/fonts, /config.py.
# Each committed frame goes to FRAME_FD as a 20-byte header + RGBA payload:
#   b"AMXF", u32 frame, u32 update_us, u8 blend, u8 brightness(0-255), u8 ambient,
#   u8 pad, u32 ticks_ms (the clock plugins see, virtual or real)
# followed by the surface on show (65536 bytes; surface 1 at blend 255, else 0)
# and, only when 0 < blend < 255, surface 1 as well.
import gc
import select
import struct
import sys
import os
import vfs

ROOT, FRAME_FD, FPS, VIRTUAL, MAX_FRAMES, DELAY, EPOCH, SLOWDOWN = sys.argv[1:9]
NAMES = sys.argv[9:]
FPS = float(FPS)
VIRTUAL = VIRTUAL == "1"
MAX_FRAMES = int(MAX_FRAMES)
DELAY = float(DELAY)

out = open("/dev/fd/" + FRAME_FD, "wb")

vfs.umount("/")
vfs.mount(vfs.VfsPosix(ROOT), "/")
os.chdir("/")
# '', .frozen and /lib as on the device. /emu (our shims) goes first; /frozen is
# vendor/artmatrix/modules/python, which the firmware freezes and we can't.
sys.path[:] = ["/emu", "", ".frozen", "/frozen", "/lib"]

import _emu  # noqa: E402

_emu.epoch_offset = int(EPOCH)
_emu.slowdown = max(1.0, float(SLOWDOWN))
if VIRTUAL:
    _emu.virtual_ms = 0

import time  # noqa: E402  (the shim, now that /emu is on the path)

_emu.frame_start_us = time._t.ticks_us()  # the virtual clock reads from here

import emu_boot  # noqa: E402,F401  (builtins: screen, display, color, ...)

try:
    from easing import easeOutCubic
except ImportError:
    def easeOutCubic(x):
        return 1 - (1 - x) ** 3

# --- vendor/artmatrix/firmware/main.py, the plugin-running parts -------------

screen.antialias = image.X4
screen.pen = color.white
screen.font = rom_font.nope

surfaces = (screen, image(screen.width, screen.height, display.surface(1)))
SURFACE_STATE = ("pen", "font", "antialias", "fill_rule", "alpha", "clip")
DEFAULT_STATE = {key: getattr(screen, key) for key in SURFACE_STATE}
plugin_state = {}
slot_owner = [None, None]
plugin_failures = {}
PLUGIN_MAX_FAILURES = 5
FADE_DURATION = 500


def capture_state(surface):
    return {key: getattr(surface, key) for key in SURFACE_STATE}


def apply_state(surface, state):
    for key, value in state.items():
        if value is not None:
            setattr(surface, key, value)


def import_plugin(name):
    import builtins
    surface = surfaces[0]
    if slot_owner[0] is not None:
        plugin_state[slot_owner[0]] = capture_state(surface)
    apply_state(surface, DEFAULT_STATE)
    builtins.screen = surface
    module = __import__(f"/lib/plugins/{name}")
    plugin_state[name] = capture_state(surface)
    slot_owner[0] = None
    return module


def bind(name, slot):
    import builtins
    surface = surfaces[slot]
    if slot_owner[slot] != name:
        if slot_owner[slot] is not None:
            plugin_state[slot_owner[slot]] = capture_state(surface)
        surface.alpha = 255
        surface.clip = rect(0, 0, surface.width, surface.height)
        surface.pen = color.black
        surface.clear()
        apply_state(surface, plugin_state.get(name, DEFAULT_STATE))
        slot_owner[slot] = name
    builtins.screen = surface


def run_plugin(name, module, slot):
    bind(name, slot)
    display.set_hold(True)
    try:
        module.update()
    except MemoryError:
        raise
    except Exception as e:  # noqa: BLE001
        count = plugin_failures.get(name, 0) + 1
        plugin_failures[name] = count
        if count <= PLUGIN_MAX_FAILURES:
            print(f"plugin {name} update failed ({count}/{PLUGIN_MAX_FAILURES}):")
            sys.print_exception(e)
        return count < PLUGIN_MAX_FAILURES
    finally:
        held = display.set_hold(False)
        if held:
            print(f"plugin {name} calls display.update(); the frame is the host's, so it was ignored")
    plugin_failures.pop(name, None)
    return True


# --- emulator plumbing --------------------------------------------------------

poller = select.poll()
poller.register(sys.stdin, select.POLLIN)


def read_input():
    """Host commands on stdin, one per line: `B SW_A 1`, `S 32768`, `N` (next)."""
    skip = False
    while poller.poll(0):
        line = sys.stdin.readline()
        if not line:
            poller.unregister(sys.stdin)
            break
        parts = line.split()
        if not parts:
            continue
        if parts[0] == "B" and len(parts) == 3:
            _emu.buttons[parts[1]] = parts[2] == "1"
        elif parts[0] == "S":
            _emu.sensor = int(parts[1])
        elif parts[0] == "N":
            skip = True
        elif parts[0] == "Q":
            raise SystemExit
    return skip


HEADER = bytearray(20)


def emit(frame, update_us, blend):
    struct.pack_into("<4sIIBBBBI", HEADER, 0, b"AMXF", frame, update_us, blend,
                     int(display.brightness * 255), 1 if display.ambient else 0, 0,
                     time.ticks_ms())
    out.write(HEADER)
    # the surface on show first: 1 at blend 255, otherwise 0
    out.write(display.surface(1 if blend == 255 else 0))
    if 0 < blend < 255:
        out.write(display.surface(1))
    # FileIO is unbuffered; flush() would fsync() a pipe and raise EINVAL


modules = []
for name in NAMES:
    try:
        modules.append((name, import_plugin(name)))
        print(f"loaded {name}")
    except Exception as e:  # noqa: BLE001
        print(f"plugin {name} failed to import, so it's off:")
        sys.print_exception(e)

if not modules:
    print("nothing to run")
    sys.exit(1)

gc.collect()
# carry the virtual time imports used into the base: the clock must never go
# backwards (plugins take `last = ticks_ms()` at import)
if VIRTUAL:
    _emu.virtual_ms = time._virtual_us() / 1000
    _emu.frame_start_us = time._t.ticks_us()
frame_ms = 1000 / FPS
current, current_slot, prev, prev_slot = 0, 0, 0, 1
fading = False
fade_start = last_changed = time.ticks_ms()
frame = 0

# what to show next: firmware/scheduler.py, as the patched main.py uses it.
# With no hooked plugins it reduces to the stock slideshow every DELAY s.
import scheduler  # noqa: E402

sched = scheduler.Scheduler(DELAY)

while MAX_FRAMES == 0 or frame < MAX_FRAMES:
    t0 = time._t.ticks_us()  # real clock, even under the virtual one
    _emu.frame_start_us = t0
    start = time.ticks_ms()
    want_next = read_input()
    name, module = modules[current]

    if fading:
        progress = min(1.0, time.ticks_diff(time.ticks_ms(), fade_start) / FADE_DURATION)
        mix = int(255 * easeOutCubic(progress))
        sched.background(modules, prev, current)
        run_plugin(modules[prev][0], modules[prev][1], prev_slot)
        run_plugin(name, module, current_slot)
        if progress >= 1.0:
            fading = False
        display.update(mix if current_slot else 255 - mix)
    else:
        sched.background(modules, current)
        healthy = run_plugin(name, module, current_slot)
        display.update(255 if current_slot else 0)
        nxt = sched.pick(modules, current) if len(modules) > 1 else current
        if (want_next or not healthy) and nxt == current and len(modules) > 1:
            nxt = (current + 1) % len(modules)      # n in the viewer, or a broken plugin
        if nxt != current:
            print(f"showing {modules[nxt][0]} at {time.ticks_ms() / 1000:.1f} s")
            prev, prev_slot = current, current_slot
            current = nxt
            current_slot = 1 - prev_slot
            run_plugin(modules[current][0], modules[current][1], current_slot)
            fading = True
            fade_start = last_changed = time.ticks_ms()
            sched.shown()
            gc.collect()

    update_us = time.ticks_diff(time._t.ticks_us(), t0)
    emit(frame, update_us, display.committed or 0)
    frame += 1

    # a frame lasts at least the cap's period, and at least its estimated
    # device cost (slowdown x what it took here)
    device_ms = update_us * _emu.slowdown / 1000
    if VIRTUAL:
        _emu.virtual_ms += max(frame_ms, device_ms)
    else:
        spare = max(frame_ms, device_ms) - time.ticks_diff(time.ticks_ms(), start)
        if spare > 0:
            time.sleep_ms(int(spare))
