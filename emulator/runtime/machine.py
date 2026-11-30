# Emulator extension of the unix port's built-in `machine`. It's an extensible
# built-in module (extmod/modmachine.c, MP_REGISTER_EXTENSIBLE_MODULE), so this
# file shadows it; we import the real one with sys.path emptied and re-export.
import sys

_me = sys.modules.pop("machine")
_path = sys.path[:]
sys.path.clear()
try:
    import machine as _builtin
finally:
    sys.path.extend(_path)
    sys.modules["machine"] = _me

for _k in dir(_builtin):
    if not _k.startswith("__"):
        globals()[_k] = getattr(_builtin, _k)

import _emu


class _Board:
    SW_A = "SW_A"
    SW_B = "SW_B"
    SW_C = "SW_C"
    SW_USER = "SW_USER"


class Pin:
    IN = 0
    OUT = 1
    OPEN_DRAIN = 2
    PULL_UP = 1
    PULL_DOWN = 2
    IRQ_FALLING = 4
    IRQ_RISING = 8
    board = _Board

    def __init__(self, id, mode=-1, pull=-1, value=None):
        self.id = id
        self._out = value or 0

    def init(self, *args, **kwargs):
        pass

    def value(self, v=None):
        if v is not None:
            self._out = v
            return None
        if self.id in _emu.buttons:
            # buttons read 0 while pressed (docs/builtins.md)
            return 0 if _emu.buttons[self.id] else 1
        return self._out

    __call__ = value

    def on(self):
        self._out = 1

    def off(self):
        self._out = 0

    def irq(self, handler=None, trigger=0, hard=False):
        # No interrupts in the emulator; poll Pin.value() instead.
        return None


def unique_id():
    return b"\xa1\x7e\x5a\x00\x12\x34\x56\x78"


def freq(*args):
    return 150_000_000


def reset():
    raise SystemExit("machine.reset()")


soft_reset = reset


class ADC:
    def __init__(self, *args, **kwargs):
        pass

    def read_u16(self):
        return _emu.sensor


class I2C:
    # Nothing is plugged into the Qw/ST ports in the emulator.
    def __init__(self, *args, **kwargs):
        pass

    def scan(self):
        return []

    def __getattr__(self, name):
        def missing(*args, **kwargs):
            raise OSError(19, "ENODEV (emulator has no I2C devices)")
        return missing
