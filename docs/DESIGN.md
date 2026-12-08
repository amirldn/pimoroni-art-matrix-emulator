# Designing for the Art Matrix panel

What the panel does to colour, type and motion, and how to steer the rear
LEDs, worked out from the firmware source and checked in the emulator. It
doesn't prescribe layouts.

## What the panel does to colour

Measured through the emulator's model of the driver (`docs/EMULATOR.md`) with
`./amx run design/swatches`:

- **The panel is gamma-corrected.** Values go through gamma 2.2 to 14 bits,
  then a 4×4 dither to 10 bits (`docs/PLATFORM.md`, *Hardware*). Equal 8-bit
  steps look equal on the panel. Generic HUB75 setups often do no such
  correction, so palettes tuned on one will look different here.
- **Black is off.** `0,0,0` is the panel's own dark plastic, the strongest
  contrast available. Large dark-grey fills just make the panel look
  unlit-but-on; prefer true black for background.
- **Low values sparkle rather than fade.** Any non-zero channel keeps at least
  one LED in 16 lit. Below roughly 10% of a channel, gradients turn into a
  visible dither pattern, and it gets worse as brightness drops: at 25%
  brightness the lowest quarter of every ramp is near-black sparkle. Keep
  anything that must read at night above ~25% in at least one channel.
- **Saturated colours hold up; dim pastels don't.** A colour carried by one
  strong channel survives brightness changes better than one built from three
  middling channels.
- **The top quarter colours the wall.** See *The rear glow*.

## The rear glow

Four WS2812 LEDs on the back light the wall. **A plugin can't set them
directly**: the only Python control is `display.set_ambient(on)`
(`vendor/artmatrix/modules/c/artmatrix/artmatrix_bindings.cpp:361-367`). They
follow the picture, by rules that make them steerable
(`driver/artmatrix.cpp:548-585,861-893`; constants `artmatrix.hpp:281-293`):

```
 x:  0      32      64      96     128
     +-------+-------+-------+-------+  y 0
     | LED 1 | LED 2 | LED 3 | LED 4 |     each LED's zone
     +-------+-------+-------+-------+  y 32
     |                               |
     |   the rest of the picture     |     doesn't touch the LEDs
     |                               |
     +-------------------------------+  y 128
```

- **Each zone sets its LED's hue, never its brightness.** Pixels with every
  channel ≤ 16 are ignored. The rest are averaged, and the average is scaled
  so its brightest channel is full. A dim navy zone lights its LED bright
  saturated blue, not dim navy (see aurora in the emulator).
- **One pixel is enough.** A single pixel just above the cut-off (e.g. one
  channel at 24) in a zone that's otherwise black lights that LED fully in
  that pixel's hue, while barely showing on the panel. So each LED is
  individually controllable in hue, by drawing. `./amx run design/ambient`
  shows both ways.
- **Anything lit in the zone joins the average.** For a clean colour, keep the
  rest of that zone black (≤ 16), or accept the mix.
- **All black turns that LED off.** That's the only way to darken one LED on
  its own.
- **Brightness is shared.** All four follow the panel's brightness × 0.6, and
  `set_ambient(False)` turns them all off.
- **They lag a little.** On a steady 60 Hz tick each LED closes a quarter of
  the gap to its zone's colour, so a change settles in about ¼ s. Flicker in
  the top rows is smoothed out; a deliberate colour change reads as a fade.
- **During fades between plugins** they follow the blended picture.

Design consequences: the top 32 rows are a control surface as well as part of
the picture. A plugin can put its key colour there (album art, a sky) and let
the wall echo it, or keep the top dark and place four steering pixels to give
the wall its own colours. The four LEDs sit in a row across the top of the
back (seen on the device), as the emulator draws them; how far the light
spreads on a real wall is still a guess.

### Direct control needs custom firmware

Zone steering gives each LED its own hue but not its own brightness, and ties
the wall to the picture. Python can't take the LEDs over: core1 owns the PIO
on the LED pin and resends all four every tick, sending black while
`set_ambient(False)` is in effect (`driver/artmatrix.cpp:833-836,861-893`).
Direct control means **custom firmware**:

- C change, small: a `display.set_leds([(r, g, b)] * 4)` (and a way to hand
  control back) that `led_tick()` sends instead of the zone colours while
  set, exposed in `artmatrix_bindings.c/.cpp` beside `set_ambient`. Keep the
  `AMBIENT_SCALE` cap and the brightness-follows-panel behaviour.
- Cost: build with `vendor/artmatrix/ci/`, flash the UF2 over USB
  (recoverable: the official UF2 can always go back on via BOOTSEL), then
  carry the patch across every Pimoroni firmware update. Plugins using it
  wouldn't run on stock firmware, so make them fall back to zone steering.
- Worth offering upstream as a pull request: it's self-contained.
- Mimic the call in the emulator's `_artmatrix.py` first, to design with it
  before any firmware exists.

Only worth it if a design really needs per-LED dimming or wall colours
independent of the picture.

## Type

37 ROM pixel fonts ship in `/rom/fonts` (`./amx run design/specimen` shows
them all on the LED look). Pixel fonts only scale by whole numbers, so the
font choice sets the text size. Shortlist by job:

| Job | Font | Height | Why |
|---|---|---|---|
| Dense data (callsigns, times) | `sins` | 12 | Thin, even, very legible small; it's also `text.scroll`'s default |
| Bold numerals | `match` | 12 | Heavy strokes survive low brightness |
| Labels the firmware itself uses | `nope` | 13 | Rounded bold; the status pill uses it, so it reads as "system" |
| Large display | `absolute`, `salty` | 16-17 | Wide and bold; for a clock or a single big number |
| Smallest legible | `desert` | 10 | Last resort; thin strokes dither away when dim |

Vector fonts (`.af`) can be any size but need antialiasing, which blurs at
this resolution. Use them only for large text.

## Motion

- The firmware has no frame cap: a plugin's cost is its frame rate. Animate on
  **elapsed time** (`time.ticks_ms()` deltas), never per frame, or speed will
  vary with load. The emulator's `--slowdown` exists to catch this.
- Rotation is cheap when it's one native call: `brush.image(img, mat3)` fills
  a shape with a transformed image. Per-pixel Python is not.
- Fades between plugins are the firmware's (500 ms, ease-out). A plugin's own
  transitions should feel like part of the same family.

## Working method

1. Mock as a plugin folder under `design/` with fake data, and look at it with
   `./amx run design/<mock>` (live, reloads on save), at full and low
   brightness.
2. Record decisions here.
3. Then build the real plugin under `plugins/`.
