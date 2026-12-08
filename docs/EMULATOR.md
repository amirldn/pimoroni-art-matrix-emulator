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
`./amx render … --wall` does the same headless. The LEDs sit in a row across
the top of the back, as on the device; how light spreads on the wall is an
assumption.

What this shows truthfully: how dark colours quantise and dither, especially
at low brightness (drag the brightness slider down and watch gradients turn
to sparkle), and that pure black is off while any non-zero channel keeps at
least a dithered glimmer.

## Where it can't match the hardware

| Difference | Effect | What we do about it |
|---|---|---|
| **Speed.** The host is ~100× faster than the RP2350 running one core of PicoVector plus the MicroPython interpreter | Plugins would look smoother than they will be | `--slowdown K` (default 62) pads every frame to K× its host cost and, headless, runs the clock K× faster inside a frame. **K was measured** with the bench against an M1 Pro (vector workload; pure Python is nearer 40×, so Python-heavy plugins look a little slow). Another host wants its own measurement. The viewer shows host ms and estimated device ms |
| **Raster vs interpreter ratio.** C++ (PicoVector) and bytecode don't slow down by the same factor on the M33 | A heavily-vector plugin and a heavily-Python one get the same K | Calibrate per plugin on hardware (below) |
| **64-bit build.** Objects are ~2× bigger and floats are boxed (`REPR_A`), where the device is 32-bit with inline floats (`REPR_C`) | Memory use differs | Heap is set to 16 MB to stand in for the device's 8 MB. Treat "fits here" as a hint, not a promise |
| **Viper on x86-64** (under Rosetta: MicroPython has no arm64 native emitter) | Viper `int` is 64-bit here, 32-bit on the device. Arithmetic that relies on 32-bit wrap-around differs | `ptr32` loads are patched to sign-extend, as on the device, which fixes the common case (signed tables). Wrap-around maths is not emulated |
| **Networking.** macOS sockets, not lwIP | Timing, DNS, and one semantic: writing to a still-connecting socket | `emu_net.py` makes `fetch` wait for the connect (lwIP returns "try again"; macOS raises `ENOTCONN`). Real Wi-Fi latency and dropouts aren't modelled |
| **No hardware peripherals** | `breakout_*` sensors, `ulab`, the mic, SD card, I2C are missing; `mic.*` reads 0 | Plugins needing them won't import (3 official ones) |
| **No web UI** | `config.html` isn't served | `--config plugin.key=value` writes `config.json` the way the form would |
| **Rear LEDs on a wall** | Real spread depends on the wall and the distance | The colour and level sent to each LED are exact; the wall picture is a guess |
| **Panel light** | A monitor can't show LED brightness, and the dot/glow are a stylisation | Judge colour choices on the device before committing to them |

## Fake API data (fixtures)

Plugins that fetch from web APIs can run against canned responses:

```bash
./amx run mine --fixtures fixtures/example --config 'mine.api_base={{base}}'
```

`--fixtures DIR` (repeatable, first match wins) serves `DIR` over HTTP on
`127.0.0.1:8129` for the length of the run, by request path and method, and
logs each request in the run's output. Status codes, headers and sequences
(a 401 then a 200, a track that changes every few polls) come from
`NAME.meta.json` sidecars; `{{base}}` in fixture files and `--config` values
is the server's address. The plugin's one setting, `api_base`, sends all its
requests there. Layout, sidecars, sequences and the plugin convention:
[FIXTURES.md](FIXTURES.md); `fixtures/fetch_probe` is the end-to-end self-test.

## Checks

`./amx check` renders a plugin headless once per **case** and fails if any
case goes wrong. It's the "does it still work" test to run after every change.

```bash
./amx check fixtures/fetch_probe              # cases from fixtures/fetch_probe/checks.json
./amx check mine --case busy=fixtures/busy,fixtures/common --require 'ready'
./amx check mine --only busy -v               # one case, with the plugin's output
```

Each case prints one line (`PASS`/`FAIL`, frames, plugin time, `update()`
cost), and the run ends with a summary. The exit code is 0 only if every case
passes. Each case writes `out/checks/<plugin>/<case>.png`, 8 frames sampled
evenly across the run with the LED look (`--strip`, `--scale`), and
`<case>.log`, the full output.

### Cases

Without `--case` or `--cases FILE`, cases come from `checks.json` in the
plugin's folder, or there's one plain case with no fixtures. A case file:

```json
{
  "frames": 400,
  "cases": {
    "example": {
      "fixtures": ["../example"],
      "require": ["^PROBE PASS$"],
      "forbid": ["PROBE FAIL"]
    },
    "dim": {"brightness": 0.2, "config": {"empty": 1}}
  }
}
```

| Key | Meaning | Default |
|---|---|---|
| `fixtures` | fixture folders, layered (first match wins), relative to the case file | none |
| `config` | the plugin's settings, as `--config` would give them | `{}` |
| `frames`, `fps` | how long to render | 600, 60 |
| `slowdown` | as `render --slowdown` | **1** (see timing) |
| `at` | pretend UTC time, e.g. `2026-12-18T09:00` | now |
| `brightness` | panel brightness for the strip | 1 |
| `require`, `forbid` | regexes matched against the whole output (plugin prints and fixture request lines), multiline | none |
| `max_ms` | budget for `update()`, ms | none |

Keys at the top level apply to every case; a case's own keys win. On the
command line, `--case NAME=DIR,DIR` adds a case (`NAME=` for none; folders
relative to the current one), `--config KEY=VALUE`, `--require` and
`--forbid` are added to every case, and `-n`, `--fps`, `--slowdown`, `--at`,
`--brightness` and `--max-ms` replace the cases' values.

When a case has fixtures, `api_base` is set to `{{base}}` (the fixture
server's address) unless the case sets it, so a plugin that follows the
`api_base` convention ([FIXTURES.md](FIXTURES.md)) needs nothing more.

### What fails a case

- the plugin fails to import;
- `update()` raises, even once (5 in a row is also reported as "skipped": the
  firmware moves on from the plugin);
- any other traceback in the output;
- no frames, or fewer than asked for (the emulator stopped);
- a `require` pattern that doesn't match, or a `forbid` pattern that does;
- a fixture folder that doesn't exist;
- `update()`'s mean over the run above `max_ms`. That's real host time per
  frame, from every frame but the first, so it doesn't depend on `slowdown`.
  The line also shows the worst frame and the device estimate (mean x
  `SLOWDOWN`). `render`'s summary averages only the last 120 frames, so it
  shifts with what's on screen at the end.

### Timing

Three clocks are in play:

- **The plugin's clock** (`time.ticks_ms()`) is virtual. Each frame advances
  it by `max(1000 / fps, host cost x slowdown)` ms (`emulator/runtime/run.py`,
  the `virtual_ms +=` line near the end), and inside a frame it runs at
  `slowdown` times real time (`emulator/runtime/time.py`, `_virtual_us`). A
  render runs as fast as the host can, typically 10 to 30 times faster than
  real time.
- **`fetch`'s timeouts** use the real clock (`emulator/runtime/emu_net.py`),
  so a request takes a few frames of real time.
- **The fixture server** is on the real clock: `seconds` steps and
  `{{step_ms}}` count wall time.

So at the default `slowdown` of `render` (100), how much plugin time a run
covers depends on how fast the host is that day. `check` defaults to
`slowdown` 1, where every frame is exactly `1/fps` of plugin time (while
`update()` costs under that), so `frames / fps` is the plugin time covered and
a plugin that polls every P seconds gets about `frames / fps / P` polls,
every run.

For repeatable cases:

- step fixture sequences by `times`, not `seconds`;
- choose `frames` to cover the polls you need: steps x poll interval x fps,
  plus a margin for the requests themselves;
- if the plugin's poll interval is long, give it a setting and shorten it in
  the case's `config`.

## Compatibility

`emulator/tools/sweep.py` renders every official plugin headless and writes
`out/sweep/report.md` and a contact sheet. Last run (2026-11-30): **43 of 46
run cleanly.** The three that don't are hardware-bound: `co2_matrix`
(`breakout_scd41`), `galileo_thermometer` (`breakout_bme280`), `kritter`
(`ulab`).

## Calibrating against the device

`emulator/tools/bench` is an ordinary plugin that runs three fixed workloads
in turn, 120 timed frames each, and prints one line per workload, then starts
again:

- **vector**: the now-playing disc. A 160 px cover drawn at import, rotated
  onto a 128 px circle with `brush.image` (bilinear), alpha pies, strokes,
  the rim arcs, an alpha card and three lines of pixel-font text.
- **python**: 1000 passes of integer and float arithmetic, list and dict work
  and a function call. No drawing.
- **blit**: one 128×104 image blitted to the screen.

```text
bench vector: 0.34 ms/frame (n=120, min 0.32, max 0.47)
bench python: 0.69 ms/frame (n=120, min 0.65, max 0.83)
bench blit: 0.02 ms/frame (n=120, min 0.02, max 0.04)
```

The current workload and the last results are also drawn at the top of the
screen. Only the workload is timed, with `time.ticks_us()`. Everything is
fixed (sizes, loop counts, the disc's angle per frame), so both sides do the
same work.

**On the host**, render at `--slowdown 1`. From this repo's root:

```bash
./amx render emulator/tools/bench --slowdown 1 -n 760
```

From a project that keeps this repo as the `emulator/` submodule:

```bash
./amx render emulator/emulator/tools/bench --slowdown 1 -n 760
```

760 frames is two rounds. Use `render`, not `run`: under `render` the clock a
plugin sees runs at `--slowdown` times real time inside a frame
(`emulator/runtime/time.py`), so at 1 the numbers are real host time, and at
the default they are the host's estimate of the device (62× the same
numbers). Under `run` the clock is real, whatever `--slowdown` says.

**On the device**, switch every other plugin off so the bench isn't faded in
and out, then:

```bash
scripts/deploy.sh emulator/tools/bench
mpremote repl
```

Switch it on at `http://<name>.local`. The `bench ...` lines appear in the
REPL (Ctrl-] leaves it). On the device `ticks_us()` is the hardware
microsecond timer. 120 frames at an estimated 35 to 70 ms takes a few seconds
per workload.

Quicker, with no settings touched: run the bench from the host over USB. This
stops the device's own program for the run (the builtins `screen`, `brush`
and friends are still there). `mpremote reset` brings it back; not
`mpremote soft-reset`, which leaves the board at the prompt with the
program (and the web page) stopped:

```bash
{ cat emulator/tools/bench/__init__.py; printf '\nfor _ in range(760):\n    update()\n    display.update()\n'; } > /tmp/bench_drive.py
mpremote run /tmp/bench_drive.py
mpremote reset
```

Measured 2026-12-08, second round, device against an M1 Pro host:

| workload | device | host | K |
|---|---|---|---|
| vector | 21.3 ms | 0.34 ms | 62 |
| python | 28.5 ms | 0.71 ms | 40 |
| blit | 3.2 ms | 0.02 ms | ~160 (too small on the host to divide well) |

**K** for each workload is device ms ÷ host ms (at `--slowdown 1`), from the
second round on both sides. Put the vector K in `SLOWDOWN` in
`emulator/host/amx.py`, since most plugins are drawing-bound. If the python
K is far from it, a per-plugin K is worth adding. The python workload also
carries the 64-bit build's boxed floats, so part of its K is that, not the
interpreter.

## Troubleshooting

- `./amx build` rebuilds; `rm -rf .cache/micropython` starts the build from
  scratch.
- A plugin's `print()` and tracebacks appear in the terminal and the viewer's
  Output panel.
- `--at 2026-12-18T09:00` fakes the date and time (UTC), for clock and
  calendar plugins.
