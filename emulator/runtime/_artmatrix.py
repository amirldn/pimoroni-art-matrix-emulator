# Emulator stand-in for the `_artmatrix` C module
# (vendor/artmatrix/modules/c/artmatrix/artmatrix_bindings.c): the same methods,
# backed by bytearrays instead of PSRAM + a PIO/DMA panel driver. run.py reads
# the committed frame and ships it to the host, which models the LED panel.
import _emu

WIDTH = 128
HEIGHT = 128
SCRATCH_WIDTH = 128
SCRATCH_HEIGHT = 128

_FRAME = WIDTH * HEIGHT * 4


class artmatrix:
    def __init__(self):
        self._surfaces = (bytearray(_FRAME), bytearray(_FRAME))
        self._scratch = bytearray(_FRAME)
        self._hold = False
        self._held = 0
        self.committed = None      # blend of the last update(), read by run.py
        self.brightness = 1.0
        self.ambient = True

    # The device type exposes surface 0 through the buffer protocol
    # (memoryview(display)); a Python class can't, so use surface(0).
    def surface(self, n):
        return self._surfaces[n]

    def scratch(self):
        return self._scratch

    def update(self, blend=0):
        if self._hold:
            self._held += 1
            return
        self.committed = blend

    def set_hold(self, hold):
        held, self._held = self._held, 0
        self._hold = bool(hold)
        return held

    def set_blocking(self, blocking):
        pass

    def is_busy(self):
        return False

    def set_brightness(self, value):
        self.brightness = max(0.0, min(1.0, float(value)))

    def set_ambient(self, on):
        self.ambient = bool(on)

    def set_current_limit(self, amps):
        pass

    def force_on(self, on=True):
        pass

    def calibrate(self):
        pass

    def calibrated(self):
        return True

    def power_stats(self):
        # Nothing to measure in the emulator; the shape matches docs/builtins.md.
        return (0, 0, 0, 0, 0, 0, False, 0.0, 0.0, 1.0, 1.0, 1.0, 1.0, 1.0)

    def sensor(self):
        return _emu.sensor

    def hear(self, out):
        # No microphone: leave the analysis buffer at zeros.
        pass
