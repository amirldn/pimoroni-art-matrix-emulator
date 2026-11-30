# The emulator

```bash
./amx run aurora                 # live, in the browser, reloads when you save
./amx run plugins/mine flow      # several: they rotate, with the device's fades
./amx render aurora -n 120 --gif out/aurora.gif
./amx list
```

The first run builds everything it needs (about a minute): a Python venv in
`.cache/venv` and MicroPython in `.cache/micropython`.

## How it works, and why this approach

Three options were weighed:

| Option | Fidelity | Cost |
|---|---|---|
| A pure-Python shim of `screen`/`brush`/`shape`… drawn with Pillow | Low. Re-implements a rasteriser, AA, fonts, brushes, blend modes; every difference is a bug we'd invent | High, and never finished |
| Pimoroni's browser simulator, [try.badgewa.re](https://try.badgewa.re) | High for PicoVector, but it's the Badgeware badge, not Art Matrix: different screen, builtins, plugin loader | None, and not ours to change |
| **The real MicroPython + the real PicoVector, built natively** | High. Plugins run unmodified against the same C++ rasteriser, decoders and fonts | A build script and a few shims |

PicoVector is written to be portable: the core has host tests
(`vendor/picovector-micropython/picovector/tests/CMakeLists.txt`) and the
bindings already support "non-pico targets (e.g. the WebAssembly simulator)"
(`picovector_micropython.cmake`). So:

1. **`emulator/build.sh`** fetches MicroPython at the commit the firmware pins
   (`pimoroni/micropython@f5a71a6f`, read from `vendor/artmatrix/ci/micropython.sh`),
   applies `emulator/patches/`, and builds the **unix port** with
   `emulator/usermod/picovector/micropython.mk`: the same source list as the
   firmware's CMake, plus the micropython-lib packages the firmware freezes
   (`emulator/manifest.py`).
2. **`emulator/runtime/`** is mounted at `/emu` in a device-shaped filesystem
   (`.cache/devices/<pid>/`: `/lib/plugins`, `/rom/fonts`, `/config.py`, the
   firmware's `/lib/*.py`) and put first on `sys.path`. It holds small stand-ins
   for what only exists on hardware: `_artmatrix` (the panel), `machine.Pin`
   (buttons), `board`, and a `time` that reports UTC like the device and can
   run on a virtual clock. Everything else (the `text`/`rom_font`/`SpriteSheet`
   helpers, `fetch`, `plugin_config`, `timezones`, `easing`, `qr_screen`) is the
   firmware's own code, unmodified.
3. **`run.py`** plays the part of the firmware's plugin loop
   (`import_plugin`/`bind`/`run_plugin`/fades from `firmware/main.py`) and
   streams each committed frame over a pipe.
4. **`emulator/host/amx.py`** (normal Python) drives it, shows frames in a
   browser page with an LED look, or writes PNG/GIF.

## The LED look

`emulator/host/led.py` and the viewer reproduce the driver's colour pipeline,
reading the tables out of the vendored driver so they can't drift:
brightness → CIE L* → OE duty step + gamma-table scale; each 8-bit channel →
`GAMMA_14BIT` → + 4×4 Bayer dither → 10 bits of LED light. That light is then
drawn as round dots with dark gaps and an optional glow. The pipeline is the
device's; **the dots and glow are a look**, chosen to read like an LED panel on
a monitor.

The **rear LEDs** are modelled exactly (`led.Ambient`): the four zones, the
≤ 16 cut-off, the hue normalisation, the 60 Hz quarter-gap smoothing on the
plugin's clock, and the drive level. The viewer shows the four values each
LED is sent and paints them as glows on a wall behind the frame;
`./amx render … --wall` does the same headless. The LED positions (evenly
along the top) and how light spreads on the wall are assumptions.

What this shows truthfully: how dark colours quantise and dither, especially
at low brightness (drag the brightness slider down and watch gradients turn
to sparkle), and that pure black is off while any non-zero channel keeps at
least a dithered glimmer.

## Where it can't match the hardware

| Difference | Effect | What we do about it |
|---|---|---|
| **Speed.** The host is ~100× faster than the RP2350 running one core of PicoVector plus the MicroPython interpreter | Plugins would look smoother than they will be | `--slowdown K` (default 100) pads every frame to K× its host cost and, headless, runs the clock K× faster inside a frame. **K is an estimate** from one comment in `game_of_life` ("~20fps"). The viewer shows host ms and estimated device ms |
| **Raster vs interpreter ratio.** C++ (PicoVector) and bytecode don't slow down by the same factor on the M33 | A heavily-vector plugin and a heavily-Python one get the same K | Calibrate per plugin on hardware (below) |
| **64-bit build.** Objects are ~2× bigger and floats are boxed (`REPR_A`), where the device is 32-bit with inline floats (`REPR_C`) | Memory use differs | Heap is set to 16 MB to stand in for the device's 8 MB. Treat "fits here" as a hint, not a promise |
| **Viper on x86-64** (under Rosetta: MicroPython has no arm64 native emitter) | Viper `int` is 64-bit here, 32-bit on the device. Arithmetic that relies on 32-bit wrap-around differs | `ptr32` loads are patched to sign-extend, as on the device, which fixes the common case (signed tables). Wrap-around maths is not emulated |
| **Networking.** macOS sockets, not lwIP | Timing, DNS, and one semantic: writing to a still-connecting socket | `emu_net.py` makes `fetch` wait for the connect (lwIP returns "try again"; macOS raises `ENOTCONN`). Real Wi-Fi latency and dropouts aren't modelled |
| **No hardware peripherals** | `breakout_*` sensors, `ulab`, the mic, SD card, I2C are missing; `mic.*` reads 0 | Plugins needing them won't import (3 official ones) |
| **No web UI** | `config.html` isn't served | `--config plugin.key=value` writes `config.json` the way the form would |
| **Rear LEDs on a wall** | Real spread depends on the wall, the distance and where the LEDs sit | The colour and level sent to each LED are exact; the wall picture is a guess |
| **Panel light** | A monitor can't show LED brightness, and the dot/glow are a stylisation | Judge colour choices on the device before committing to them |

## Compatibility

`emulator/tools/sweep.py` renders every official plugin headless and writes
`out/sweep/report.md` and a contact sheet. Last run (2026-11-30): **43 of 46
run cleanly.** The three that don't are hardware-bound: `co2_matrix`
(`breakout_scd41`), `galileo_thermometer` (`breakout_bme280`), `kritter`
(`ulab`).

## Calibrating against the device (once it arrives)

1. Deploy `emulator/tools/bench` (to be written: draws a fixed workload and
   prints ms per frame over USB serial) and run it on the device.
2. Run the same with `./amx render bench --slowdown 1` here.
3. Device ms ÷ host ms is the K to put in `SLOWDOWN` in `emulator/host/amx.py`.
   Do it for a vector-heavy and a Python-heavy workload; if they differ a lot,
   per-plugin K is worth adding.

## Troubleshooting

- `./amx build` rebuilds; `rm -rf .cache/micropython` starts the build from
  scratch.
- A plugin's `print()` and tracebacks appear in the terminal and the viewer's
  Output panel.
- `--at 2026-12-18T09:00` fakes the date and time (UTC), for clock and
  calendar plugins.
