# Frozen into the emulator's MicroPython: the unix port's usual set, plus the
# micropython-lib packages vendor/artmatrix/board/manifest.py freezes for
# plugins. (aioble and sdcard are left out: no Bluetooth or SD in the emulator.)
include("$(PORT_DIR)/variants/manifest.py")
require("bisect")
require("datetime")
require("urllib.urequest")
require("umqtt.simple")
