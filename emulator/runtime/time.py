# Emulator extension of the built-in `time` (extensible, like machine).
#  - localtime() returns UTC, as on Art Matrix (docs/modules.md: "time.localtime()
#    gives UTC on Art Matrix"); plugins use timezones.localtime() for wall time.
#  - optional virtual clock (_emu.virtual_ms) for deterministic headless renders.
#  - optional epoch offset (_emu.epoch_offset) to fake the date.
import sys

_me = sys.modules.pop("time")
_path = sys.path[:]
sys.path.clear()
try:
    import time as _t
finally:
    sys.path.extend(_path)
    sys.modules["time"] = _me

import _emu

ticks_add = _t.ticks_add
ticks_diff = _t.ticks_diff
mktime = _t.mktime
_real_start = _t.time()


def _virtual_us():
    elapsed = _t.ticks_diff(_t.ticks_us(), _emu.frame_start_us)
    return int(_emu.virtual_ms * 1000 + elapsed * _emu.slowdown)


def ticks_ms():
    if _emu.virtual_ms is None:
        return _t.ticks_ms()
    return (_virtual_us() // 1000) & 0x3FFFFFFF


def ticks_us():
    if _emu.virtual_ms is None:
        return _t.ticks_us()
    return _virtual_us() & 0x3FFFFFFF


def ticks_cpu():
    return ticks_us()


def time():
    v = _emu.virtual_ms
    base = _t.time() if v is None else _real_start + v / 1000
    return int(base + _emu.epoch_offset)


def time_ns():
    v = _emu.virtual_ms
    base = _t.time_ns() if v is None else int((_real_start + v / 1000) * 1_000_000_000)
    return base + int(_emu.epoch_offset) * 1_000_000_000


def gmtime(secs=None):
    # 8 fields, as on the rp2 port; the unix port adds a 9th (isdst), which
    # breaks plugins that unpack exactly 8
    return _t.gmtime(time() if secs is None else secs)[:8]


def localtime(secs=None):
    return gmtime(secs)


def sleep_ms(ms):
    if _emu.virtual_ms is None:
        _t.sleep_ms(ms)
    else:
        _emu.virtual_ms += ms


def sleep_us(us):
    if _emu.virtual_ms is None:
        _t.sleep_us(us)
    else:
        _emu.virtual_ms += us / 1000


def sleep(s):
    sleep_ms(int(s * 1000))
