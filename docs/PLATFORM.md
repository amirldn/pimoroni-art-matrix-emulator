# Art Matrix platform facts

Verified against the vendored sources, 2026-11-30. Every claim cites a file
and line in this repo, so it can be re-checked after `git submodule update`.
Abbreviations: **FW** = `vendor/artmatrix`, **PL** = `vendor/artmatrix-plugins`,
**PV** = `vendor/picovector-micropython`. Pinned versions are in
`FW/ci/micropython.sh:5-11` (MicroPython `pimoroni/f5a71a6f`, PicoVector
`01e0b85c`). PicoVector's own docs live at <https://badgewa.re/docs>; the
`PV/api/*.py` stubs are the generator's source of truth (`PV/README.md`), so
they're cited here in preference to the website.

## Hardware as the software sees it

| Fact | Source |
|---|---|
| 128×128 framebuffer, `WIDTH`/`HEIGHT` = 128, and a 128×128 scratch buffer | `FW/modules/c/artmatrix/artmatrix_bindings.c:63-66` |
| Pixels are 4 bytes, R,G,B,A in memory (`rgb & 0xff` is red) | `FW/modules/c/artmatrix/driver/artmatrix.cpp:466-471`; confirmed in the emulator: `color.rgb(255,16,1)` writes `[255,16,1,255]` |
| The heap is PSRAM only, 8 MB | `FW/board/mpconfigboard.h:39-41`, `FW/board/mpconfigboard.cmake:30` |
| `MICROPY_OBJ_REPR_C` (32-bit, floats stored inline) and `MICROPY_GC_NO_SCAN` | `FW/board/mpconfigboard.h:4-8` |
| No threads (`MICROPY_PY_THREAD 0`) | `FW/board/mpconfigboard.h` (last define) |
| PicoVector rasterises on one core: `PV_DUAL_CORE OFF`, `PV_PICO3D ON`; core1 runs the display | `FW/board/usermodules.cmake:21-30` |
| Panel: 10 bitplanes; colour goes through a 14-bit gamma 2.2 table, then a 4×4 ordered dither down to 10 bits | `FW/modules/c/artmatrix/driver/artmatrix.hpp:17,214-241`; `artmatrix.cpp:47-54,462-472` |
| Brightness: perceptual 0-1 → CIE L* → light, split between an OE pulse step (`OE_DUTY`, 12 steps) and the gamma-table scale | `artmatrix.cpp:672-708`; `artmatrix.hpp:26-36` |
| Non-zero colours never go fully dark: table entries are floored at 1, and the dither shows that as 1 lit pixel in 16 | `artmatrix.hpp:235-236`; `artmatrix.cpp:590-596` |
| Rear ambient LEDs: 4 WS2812s on a PIO, sent at 60 Hz. LED *n* averages the lit pixels (any channel > 16) of zone *n*: the top 32 rows, in four 32 px columns left to right. The average is normalised so its brightest channel is 255 (hue only), smoothed by a quarter of the gap per tick, and driven at `GAMMA_14BIT[hue] ×` panel light `× 0.6`. The chain starts at the right-hand LED | `driver/artmatrix.hpp:281-293`; `driver/artmatrix.cpp:548-585,861-893` |
| Python can't set the rear LEDs directly; `display.set_ambient(on)` is the only control | `artmatrix_bindings.cpp:361-367` |
| Wi-Fi is the CYW43 over SPI (2.4 GHz) | `FW/board/mpconfigboard.h` (`CYW43_USE_SPI`) |

## The plugin model

| Fact | Source |
|---|---|
| A plugin is a folder in `/lib/plugins/<name>/` (lowercase, underscores) with `__init__.py`, `package.json`, `thumbnail.png` (128×128), optional `config.html`; `config.json` is written by the firmware | `FW/docs/plugins.md:3-13` |
| The firmware imports it with `__import__(f"/lib/plugins/{name}")`, so **the module's top level runs once**, at startup or when switched on. Load images, fonts and shapes there | `FW/firmware/main.py:270-288`; `FW/docs/plugins.md:42` |
| `update()` is called every frame while showing; draw one frame into `screen` and return. Don't call `display.update()`: it's held, and the firmware prints a warning | `FW/firmware/main.py:324-366`; `FW/docs/plugins.md:43` |
| `screen` is **not cleared** between frames | `FW/docs/plugins.md:44` |
| `screen` is a **different image** each time the plugin comes round (two surfaces, for fades). Never keep a reference; always use the global name | `FW/firmware/main.py:76-79,291-312`; `FW/docs/plugins.md:46` |
| `pen`, `font`, `antialias`, `fill_rule`, `alpha`, `clip` are saved and restored per plugin across surfaces; a plugin starts from `antialias = X4`, `pen = white`, `font = rom_font.nope` | `FW/firmware/main.py:68-97,270-288` |
| When a plugin takes over a surface, it's cleared to black with alpha 255 and a full clip | `FW/firmware/main.py:297-309` |
| 5 consecutive `update()` exceptions → the plugin is skipped; an import failure turns it off. `MemoryError` is re-raised, not counted | `FW/firmware/main.py:248,343-358`; `FW/docs/plugins.md:47` |
| A plugin found drawing into a surface it wasn't handed gets hard cuts instead of fades | `FW/firmware/main.py:327-381` |
| Fades are 500 ms, `easeOutCubic`; if the pair of plugins takes > 25 ms a frame, the outgoing one freezes during the fade | `FW/firmware/main.py:1304-1316,1440-1450,1495-1510` |
| There is **no frame-rate cap**: the loop runs `update()`, flips, `await asyncio.sleep_ms(0)`, repeat. Frame time is whatever the plugin costs | `FW/firmware/main.py:1480-1540` |
| `"requires_internet": true` → shown only while online | `FW/docs/plugins.md:48`; `FW/firmware/main.py:497-507` |
| Multi-file plugins import siblings as `from plugins.my_plugin import helper` | `FW/docs/plugins.md:49` |
| `time.localtime()` is **UTC**; use `timezones.localtime()` for the owner's zone (default `"uk"`) | `FW/docs/modules.md:31-41`; `FW/firmware/defaults/config.py` (last line) |

## Builtins (no import)

Set up by `FW/modules/python/artmatrix/__init__.py` and its siblings:

| Name | What | Source |
|---|---|---|
| everything in `picovector`: `image`, `color`, `brush`, `shape`, `mat3`, `vec2`, `rect`, `font`, `pixel_font`, `vector_font`, `palette`, `spritesheet`, `tween`, `algorithm` | copied into builtins | `.../artmatrix/__init__.py:19-21` |
| `OFF`, `X2`, `X4` | antialias modes | `__init__.py:23-26` |
| `display` | the panel (below) | `__init__.py:28` |
| `screen` | `image(128, 128, memoryview(display))` at boot; rebound per plugin | `__init__.py:29` |
| `BUTTON_A/B/C/USER`, `UID` | button pins (pressed reads 0; USER has no pull) and the board's unique id | `__init__.py:12-17`; `FW/docs/builtins.md:30-34` |
| `sensor.read_u16()`, `mic.*` | SENS port, and a C audio analyser on it (level, bpm, beat, spectrum…) | `__init__.py:35-108` |
| `clamp`, `rnd`, `frnd` | maths helpers (`rnd(a, b)` is inclusive) | `.../artmatrix/math.py` |
| `file_exists`, `is_dir`, `free` | filesystem and memory helpers | `.../artmatrix/filesystem.py`, `memory.py` |
| `text.draw(...)`, `text.scroll(...)`, `register_glyph_renderer`, `register_sprite` | wrapped/aligned text with `[pen:r,g,b]` and `[sprite:name]` markup; scrolling text | `.../artmatrix/text.py:85-253` |
| `rom_font` | alias of `font`: `font.sins` etc. load `/rom/fonts/<name>.ppf`, `dir(font)` lists them | `.../artmatrix/text.py:263-266`; `PV/native/font_native.cpp:93-205` |
| `SpriteSheet`, `AnimatedSprite` | sprite helpers over `image.window` | `.../artmatrix/sprite.py` |

## `display`

From `FW/docs/builtins.md:9-28` and `artmatrix_bindings.c:5-40`:
`scratch()` (a shared 128×128 buffer in fast SRAM, valid only within one
`update()`), `update(blend=0)` (firmware's job, not the plugin's),
`surface(n)`, `set_hold`, `set_blocking`, `is_busy`, `set_brightness(0-1,
perceptual)`, `set_ambient`, `set_current_limit`, `force_on`, `calibrate`,
`calibrated`, `power_stats`, `sensor`, `hear`. The brightness, ambient,
current and calibration calls override the owner's settings
(`FW/docs/builtins.md:28`).

## Drawing (PicoVector at 01e0b85)

| Fact | Source |
|---|---|
| `image(w, h)` / `image(w, h, buffer)`; `image.load(path_or_bytes, w=0, h=0)` decodes PNG, JPEG, GIF natively | `PV/api/image.py:142`; `PV/native/image_png.cpp`, `image_jpeg.cpp`, `image_gif.cpp` |
| Raster primitives on `image` (`clear`, `rectangle`, `circle`, `line`, `triangle`, `put`, `get`) are **not antialiased**; vector drawing is `image.shape(s)` / `image.shapes([...])` | `PV/api/image.py:175,234-241` |
| `antialias` is `OFF`, `X2` or `X4` (supersampling) | `PV/api/image.py:29-32,107-108` |
| Shapes: `circle`, `rectangle`, `rounded_rectangle`, `squircle`, `regular_polygon`, `arc`, `pie`, `star`, `line`, `custom(paths)`; `.stroke(width)`; `.transform` takes a `mat3` | `PV/api/shape.py:32-113` |
| `mat3()`, `mat3.trs(t, degrees, scale)`, `.translate`, `.rotate(degrees)` (clockwise), `.scale`, `.multiply`, `.inverse()`; the last call in a chain applies first | `PV/api/mat3.py:19-43` |
| Pens are a `color` or a `brush`. `color.rgb/hsv/oklch(…, a=255)`, plus named colours | `PV/api/color.py:8-75` |
| `brush.image(img, transform, filter=NEAREST)` fills any shape with a transformed image; filters `image.NEAREST`, `BILINEAR`, `BICUBIC`. **This is the spinning-record primitive**: a `shape.circle` filled with a rotated cover | `PV/api/brush.py:39-58` |
| Other brushes: `gradient(LINEAR/RADIAL/CONICAL, …)`, `fractal(...)`, `pattern`, and effect brushes that act on what's underneath: `pixelate`, `blur`, `lighten`, `darken`, `erase`, `monochrome`, `dither`, `invert`, … | `PV/api/brush.py:62-200` |
| Whole-image filters: `blur`, `bloom(threshold, intensity, radius, strength)`, … | `PV/api/image.py:195-196` |
| `blit(src, at)`, `blit(src, dst_rect, filter)`, `blit(src, src_rect, dst_rect, filter)`, `blit_vspan/hspan` | `PV/api/image.py:301-325` |
| `text(text, at, font_size)` / `measure_text(...)`; `font_size` is the point size for vector fonts and an integer scale for pixel fonts | `PV/api/image.py:242-298`; `.../artmatrix/text.py:191-201` |
| ROM pixel fonts (27 `.ppf` files) | `FW/romfs/fonts/` |
| Official plugins rotate images this way, e.g. `mat3().translate().rotate()` | `PL/trilobite/__init__.py`, `PL/solar_system/__init__.py` |

## Networking: `fetch.AsyncFetch`

| Fact | Source |
|---|---|
| `AsyncFetch(host, port=None, use_tls=True, …, timeout=10)`; `.fetch(path, file=None, interval=None, headers=None, data=None, method="GET", blocking=False)`; `.update()` every frame returns `IDLE/FETCHING/DONE/ERROR` | `FW/docs/modules.md:7-29`; `FW/modules/python/fetch.py:75-108` |
| `.on_complete(fn)` / `.on_error(fn)` (decorators), `.to_json()`, `.body` (overwritten by the next fetch: copy it), `.stream`, `file=` saves to disk | `FW/docs/modules.md:16-22` |
| `update()` raises `HTTPException` on non-200 and `OSError` on network failure, then waits 30 s before retrying. **Catch both** or they count as plugin errors | `FW/docs/modules.md:27-29`; `fetch.py:97` |
| TLS certificates are **not verified** (`CERT_NONE`) | `fetch.py:283-284` |
| DNS results are cached for 30 min and persisted in `/dns-cache.json` | `fetch.py:9-20` |

## Settings: `config.html` and `plugin_config`

| Fact | Source |
|---|---|
| `plugin_config(name, defaults)` reads `/lib/plugins/<name>/config.json`; each value is coerced to its default's type: `int`, `float`, `(r,g,b)` from `#rrggbb`, `bool` = key present (a ticked checkbox) | `FW/modules/python/plugin_config.py`; `FW/docs/plugins.md:51-92` |
| `config.html` is a phew template; `{{ plugin }}` is the folder name and `placeholder` is the **plugin module**, so the page can show live module values | `FW/docs/plugins.md:86-94` |
| Saving writes `config.json` and **re-imports** the plugin; defining `process_config(form)` takes over the save | `FW/docs/plugins.md:94-96` |
| Example of a PKCE OAuth flow done entirely in `config.html` JavaScript (no client secret) | `PL/now_playing/config.html` |

## Installing plugins

| Fact | Source |
|---|---|
| Over the air, the device only installs from Pimoroni's index: `INDEX_HOST = "raw.githubusercontent.com"`, `INDEX_BASE = "/pimoroni/artmatrix-plugins/refs/heads/main"` | `FW/firmware/main.py:194-205` |
| Custom plugins go on over USB (Thonny or `mpremote`) into `/lib/plugins/`, then a reset, then switch on at `http://<name>.local` | `FW/docs/plugins.md:33-38` |
| The four plugins bundled on a new device: `aurora domain_warp flow resonance` | `FW/ci/micropython.sh:15-16` |

## Things not yet verified (need the device)

- Real frame times. One datapoint: `PL/game_of_life/__init__.py:13` says
  "Runs ~20fps with stock clock".
- How much of the 8 MB heap is free once the firmware, web server and Wi-Fi
  are up (`free()` on the device will tell us).
- Physical LED pitch and how the panel looks in a lit room.
