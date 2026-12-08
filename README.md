# Art Matrix emulator

Run [Pimoroni Art Matrix](https://shop.pimoroni.com/) plugins on a Mac,
unmodified, before (or instead of) copying them to the device.

The Art Matrix is a 128×128 RGB LED frame driven by an RP2350B running
MicroPython, with plugins drawn by PicoVector. This emulator builds the same
MicroPython (Pimoroni's fork, at the commit the firmware pins) with the real
PicoVector rasteriser compiled in, so plugins draw with the same C++ code,
fonts and image decoders as on the device. Only what exists solely on hardware
is stood in for: the panel, the buttons, the clock.

![aurora in the emulator](docs/img/aurora.gif) ![flipdots in the emulator](docs/img/flipdots.gif)

## Quick start

macOS on Apple Silicon or Intel, with the Xcode command-line tools and
Python 3.

```bash
git clone --recurse-submodules https://github.com/amirldn/pimoroni-art-matrix-emulator
```

```bash
cd pimoroni-art-matrix-emulator && ./amx run aurora
```

The first run sets up a venv and builds MicroPython (a minute or two), then
opens a live preview at http://localhost:8128. It reloads when you save a
plugin's files. More:

```bash
./amx run path/to/my_plugin           # your own plugin folder
./amx run aurora flipdots --delay 8   # rotate, with the device's fades
./amx render aurora -n 120 --gif out/aurora.gif --wall   # headless
./amx list                            # every plugin it can find
```

Options include `--brightness`, `--at 2026-12-18T09:00` (fake the date),
`--config plugin.key=value` (settings, as the plugin's web page would save
them) and `--slowdown` (see below). `./amx run --help` lists them.

## What it reproduces

- **The plugin model:** a device-shaped filesystem (`/lib/plugins`,
  `/rom/fonts`, `/config.py`), the firmware's own frozen helpers (`fetch`,
  `plugin_config`, `timezones`, `text`, `rom_font`…), its plugin loop with
  per-plugin surface state, error counting and 500 ms fades.
- **The panel's colour:** the driver's gamma 2.2 → 14-bit → 4×4 Bayer → 10-bit
  pipeline and its brightness curve, with tables read out of the vendored
  driver source. Drag brightness down to see how dark colours dither.
- **The four rear LEDs**, exactly: each takes the hue of its quarter of the
  top 32 rows, smoothed at 60 Hz, shown lighting a wall behind the frame.

![four rear LEDs lighting the wall](docs/img/ambient.gif)

- **The buttons** (keys 1-4 in the viewer) and `@micropython.viper` code.

43 of the 46 official plugins run cleanly; the other three need hardware the
emulator doesn't have (a CO2 sensor, a BME280, `ulab`).

![every official plugin, rendered headless](docs/img/official-plugins.png)

## What it can't

Speed most of all: frames are padded to an estimated device cost
(`--slowdown`, default 62×, measured with the bench on an M1 Pro host). Also
memory (a 64-bit build), viper's 64-bit integers, real Wi-Fi, sensors, and
how bright LEDs actually look. [docs/EMULATOR.md](docs/EMULATOR.md) has the
full list and why the emulator was built this way.

## Docs

| | |
|---|---|
| [docs/PLATFORM.md](docs/PLATFORM.md) | Facts about the platform: plugin lifecycle, builtins, drawing, fetch, settings, memory. Each one cites a file and line in the vendored source |
| [docs/EMULATOR.md](docs/EMULATOR.md) | How the emulator works, its limits, calibrating it |
| [docs/DESIGN.md](docs/DESIGN.md) | Designing for the panel: colour, the rear LEDs, pixel fonts, motion |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Copying plugins to the device over USB with `scripts/deploy.sh` |

`design/` holds plugins that help with design: `specimen` (every ROM font),
`swatches` (colour ramps through the LED pipeline), `ambient` (steering the
rear LEDs). Run them like any other plugin.

## Layout

| Path | What |
|---|---|
| `vendor/` | Submodules: Pimoroni's `artmatrix` firmware, `artmatrix-plugins`, and `picovector-micropython` at the commit the firmware pins |
| `emulator/build.sh` | Builds MicroPython's unix port with PicoVector, at the pinned commits |
| `emulator/runtime/` | MicroPython-side stand-ins for the panel, `machine.Pin`, `time`, and the runner |
| `emulator/host/` | `amx`: the CLI, the LED model, the browser viewer |
| `emulator/patches/` | One patch to MicroPython's x86-64 emitter, explained in the file |
| `scripts/deploy.sh` | USB deploy with `mpremote` |
| `plugins/` | Put your own plugins here (or anywhere, and pass the path) |

### Using it from your own project

Add this repo as a submodule (say at `emulator/`) and keep your plugins in
your project's `plugins/`. Run `emulator/amx` from your project's root: plugins
are looked up by name in `./plugins` first, then here, then the official ones.

## Updating the vendored code

```bash
git submodule update --remote vendor/artmatrix vendor/artmatrix-plugins
```

Then check out the commit named by `PIMORONI_PICOVECTOR_VERSION` in
`vendor/artmatrix/ci/micropython.sh` in `vendor/picovector-micropython`, and
run `./amx build`. The build refuses to run if the two disagree.

## Licence

MIT, for the code in this repository. The submodules are Pimoroni's and
MicroPython's projects, under their own licences. Not affiliated with Pimoroni.
