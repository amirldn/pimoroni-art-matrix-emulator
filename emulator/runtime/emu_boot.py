# Emulator twin of vendor/artmatrix/modules/python/artmatrix/__init__.py: puts
# the same names into builtins. Only `display` (a Python stand-in) and `screen`
# (wrapping display.surface(0) rather than memoryview(display)) differ; the
# helper modules after it are imported straight from the vendored firmware.
import binascii
import builtins
from array import array

import _artmatrix
import _emu
import board
import machine
import picovector

builtins.BUTTON_A = board.SW_A
builtins.BUTTON_B = board.SW_B
builtins.BUTTON_C = board.SW_C
builtins.BUTTON_USER = board.SW_USER

builtins.UID = binascii.hexlify(machine.unique_id()).decode("ascii")

for k, v in picovector.__dict__.items():
    if not k.startswith("__"):
        setattr(builtins, k, v)

builtins.OFF = image.OFF  # noqa: F821 (a builtin from here on)
builtins.X2 = image.X2  # noqa: F821
builtins.X4 = image.X4  # noqa: F821

builtins.display = _artmatrix.artmatrix()
builtins.screen = image(128, 128, display.surface(0))  # noqa: F821


class _Sensor:
    def read_u16(self):
        return display.sensor()  # noqa: F821


builtins.sensor = _Sensor()


class _Mic:
    # Same surface as the firmware's _Mic, fed by a display.hear() that leaves
    # zeros: there's no microphone in the emulator.
    def __init__(self):
        self._out = array("f", bytes(93 * 4))
        self._bands = memoryview(self._out)[13:29]
        self._wave = memoryview(self._out)[29:93]

    def level(self):
        return 0.0

    tone = flux = intensity = bpm = phase = level

    def active(self):
        return False

    def beat(self):
        return 0

    kick = clap = beat

    def spectrum(self):
        return self._bands

    def waveform(self):
        return self._wave


builtins.mic = _Mic()

# The firmware's own helpers, unmodified (clamp/rnd/frnd, text, rom_font,
# SpriteSheet, file_exists/is_dir, free)
__import__("/frozen/artmatrix/math")
__import__("/frozen/artmatrix/text")
__import__("/frozen/artmatrix/sprite")
__import__("/frozen/artmatrix/filesystem")
__import__("/frozen/artmatrix/memory")

# A host networking difference in fetch.AsyncFetch, smoothed over (see emu_net)
import emu_net  # noqa: E402,F401
