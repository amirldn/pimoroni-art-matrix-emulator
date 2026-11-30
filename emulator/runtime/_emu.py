# Shared emulator state, set by run.py and read by the shims (machine, time,
# _artmatrix). Not present on the device: plugins must never import it.

# Button state, keyed by board pin name; True while held down.
buttons = {"SW_A": False, "SW_B": False, "SW_C": False, "SW_USER": False}

# None = real time. Otherwise the virtual clock in ms at the start of this
# frame, advanced a fixed step per frame by run.py so headless renders are
# smooth and repeatable. Within a frame real time runs on from frame_start_us
# (a real ticks_us), so code that times itself doesn't measure 0 ms.
virtual_ms = None
frame_start_us = 0

# How many times slower the device is than this host at the same work. Under
# the virtual clock, time inside a frame runs this much faster than real, and
# every frame lasts at least slowdown x its real cost; live, frames are padded
# out by sleeping. An estimate until measured on hardware (docs/EMULATOR.md).
slowdown = 1.0

# Seconds added to the host's epoch, so `--at` can fake the date and time.
epoch_offset = 0

# The SENS port reading, 0-65535 (display.sensor / sensor.read_u16).
sensor = 0
