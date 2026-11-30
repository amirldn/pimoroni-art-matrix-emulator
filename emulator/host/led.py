"""A model of the Art Matrix LED panel, for the emulator's previews.

The colour pipeline is the firmware's, read from the vendored driver
(vendor/artmatrix/modules/c/artmatrix/driver/):

  1. brightness (0-1, perceptual) -> fraction of full light via CIE L*
     (perceptual_to_light, artmatrix.cpp:674).
  2. light -> the lowest OEn duty step that covers it, with the gamma table
     scaled by the shortfall (apply_brightness, artmatrix.cpp:687;
     OE_DUTY, artmatrix.hpp:33; apply_gamma_scale, artmatrix.cpp:590).
  3. each 8-bit channel -> GAMMA_14BIT (artmatrix.hpp:241, parsed below, not
     copied) -> + 4x4 Bayer dither -> top 10 bits (gamma_pack, artmatrix.cpp:466;
     BAYER_4X4, artmatrix.cpp:49).

What comes out is linear LED light per channel, 0-1. Turning that into a
picture on a monitor (round dots, gaps, bloom) is a look, not a measurement:
see docs/EMULATOR.md for what this can't reproduce.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

REPO = Path(__file__).resolve().parents[2]
DRIVER = REPO / "vendor/artmatrix/modules/c/artmatrix/driver"

SIZE = 128
BAYER_4X4 = np.array([0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5],
                     dtype=np.uint32).reshape(4, 4)


def _parse_array(name: str, source: str) -> list[float]:
    match = re.search(name + r"\[[^\]]*\]\s*=\s*\{([^}]*)\}", source)
    if not match:
        raise RuntimeError(f"{name} not found in the vendored driver")
    return [float(v.rstrip("f")) for v in re.findall(r"[0-9.]+f?", match.group(1))]


@lru_cache(maxsize=1)
def driver_tables() -> tuple[np.ndarray, list[float]]:
    hpp = (DRIVER / "artmatrix.hpp").read_text()
    gamma = np.array(_parse_array("GAMMA_14BIT", hpp), dtype=np.uint32)
    oe = _parse_array("OE_DUTY", hpp)
    assert len(gamma) == 256 and len(oe) == 12, (len(gamma), len(oe))
    return gamma, oe


def perceptual_to_light(value: float) -> float:
    l = max(0.0, min(1.0, value)) * 100.0
    t = (l + 16.0) / 116.0
    return t * t * t if l > 8.0 else l / 903.3


@lru_cache(maxsize=64)
def gamma_lut(brightness: float) -> tuple[np.ndarray, float]:
    """(scaled 14-bit table, OE duty) for a perceptual brightness."""
    gamma, oe = driver_tables()
    light = perceptual_to_light(brightness)
    i = 0
    while i < len(oe) - 1 and oe[i] < light:
        i += 1
    scale = min(1.0, light / oe[i])
    s = int(scale * 1024.0 + 0.5)
    lut = (gamma * s + 512) >> 10
    if s:
        lut[1:] = np.maximum(lut[1:], 1)
    lut[0] = 0
    return lut, oe[i]


def panel_light(rgba: np.ndarray, brightness: float = 1.0) -> np.ndarray:
    """RGBA uint8 (128,128,4) -> linear light per channel, float32 0-1."""
    lut, duty = gamma_lut(round(brightness, 3))
    h, w = rgba.shape[:2]
    d = np.tile(BAYER_4X4, (h // 4 + 1, w // 4 + 1))[:h, :w, None]
    levels = (lut[rgba[..., :3]] + d) >> 4          # 0..1023, gamma_pack
    return levels.astype(np.float32) * (duty / 1023.0)


def encode_srgb(light: np.ndarray) -> np.ndarray:
    """Linear light -> 8-bit for a monitor (approximate sRGB, gamma 1/2.2)."""
    return (np.clip(light, 0.0, 1.0) ** (1 / 2.2) * 255.0 + 0.5).astype(np.uint8)


@lru_cache(maxsize=8)
def _dot_mask(scale: int, dot: float) -> np.ndarray:
    """One LED cell: a soft-edged round dot, 1 inside, 0 in the gap."""
    c = (np.arange(scale) + 0.5) - scale / 2
    r = np.sqrt(c[None, :] ** 2 + c[:, None] ** 2)
    radius = dot * scale / 2
    return np.clip(radius - r + 0.5, 0.0, 1.0).astype(np.float32)


def led_image(rgba: np.ndarray, brightness: float = 1.0, scale: int = 6,
              dot: float = 0.8, bloom: float = 0.35, gap=(6, 6, 8)) -> Image.Image:
    """Render a frame as it might look on the panel: dots, dark gaps, glow."""
    light = panel_light(rgba, brightness)
    up = np.repeat(np.repeat(light, scale, axis=0), scale, axis=1)
    mask = np.tile(_dot_mask(scale, dot), (rgba.shape[0], rgba.shape[1]))[..., None]
    gap_light = (np.array(gap, dtype=np.float32) / 255.0) ** 2.2
    out = up * mask + gap_light * (1.0 - mask)
    if bloom > 0:
        small = Image.fromarray(encode_srgb(light)).resize(
            (up.shape[1], up.shape[0]), Image.BILINEAR)
        glow = small.filter(ImageFilter.GaussianBlur(scale * 1.6))
        glow_light = (np.asarray(glow, dtype=np.float32) / 255.0) ** 2.2
        out = out + bloom * glow_light
    return Image.fromarray(encode_srgb(out))


def flat_image(rgba: np.ndarray, scale: int = 1) -> Image.Image:
    """The framebuffer as-is (no LED model), optionally scaled up nearest."""
    img = Image.fromarray(rgba[..., :3].copy())
    return img.resize((img.width * scale, img.height * scale), Image.NEAREST) if scale > 1 else img


def blend(s0: np.ndarray, s1: np.ndarray, t: int) -> np.ndarray:
    """display.update(blend): t=0 shows surface 0, 255 surface 1. Same rounding
    as the driver's lerp8888 (artmatrix.cpp:478): x / 255 as (x + 128 + (x >> 8)) >> 8."""
    x = s0.astype(np.uint32) * (255 - t) + s1.astype(np.uint32) * t
    return ((x + 128 + (x >> 8)) >> 8).astype(np.uint8)


# --- the rear ambient LEDs --------------------------------------------------------
#
# Four WS2812s. Each takes its colour from one zone of the frame: the top
# AMBIENT_ROWS rows, split into LED_COUNT columns left to right. Pixels with
# every channel <= AMBIENT_BLACK are ignored; the rest are averaged and the
# average normalised so its brightest channel is 255, so a zone sets a hue,
# never a dimness (ArtMatrix::update, artmatrix.cpp:548-585). On a steady 60 Hz
# tick each LED closes a quarter of the gap to its zone's colour, then is driven
# at GAMMA_14BIT[colour] x panel light x AMBIENT_SCALE (ArtMatrix::led_tick,
# artmatrix.cpp:861-893). Constants: artmatrix.hpp:281-293. Python can only
# switch them on and off (display.set_ambient); the zones are the steering.

LED_COUNT = 4
AMBIENT_ROWS = 32
AMBIENT_BLACK = 16
AMBIENT_SCALE = 0.6
LED_PERIOD_MS = 16.667


def zone_colours(rgba: np.ndarray) -> np.ndarray:
    """(4, 3) int: each zone's normalised hue, 0 where the zone is all black."""
    out = np.zeros((LED_COUNT, 3), dtype=np.int64)
    width = rgba.shape[1] // LED_COUNT
    top = rgba[:AMBIENT_ROWS, :, :3].astype(np.int64)
    for zone in range(LED_COUNT):
        px = top[:, zone * width:(zone + 1) * width].reshape(-1, 3)
        lit = px[(px > AMBIENT_BLACK).any(axis=1)]
        if len(lit):
            mean = lit.sum(axis=0) // len(lit)          # integer, as r /= lit
            peak = int(mean.max())
            out[zone] = mean * 255 // peak if peak else 0
    return out


class Ambient:
    """The rear LEDs' state: zone sampling per frame, smoothing per 60 Hz tick."""

    def __init__(self):
        self.target = np.zeros((LED_COUNT, 3), dtype=np.int64)   # ambient_avg
        self.acc = np.zeros((LED_COUNT, 3), dtype=np.int64)      # ambient_acc
        self.last_ms = None

    def frame(self, rgba: np.ndarray, now_ms: int, enabled: bool) -> np.ndarray:
        """Take a committed frame; return the smoothed per-LED hue, (4, 3) 0-255."""
        if self.last_ms is None:
            self.last_ms = now_ms
        # the driver ticks on its own clock, frames or not: catch up the ticks
        # that fell since the last frame (it settles long before 64)
        ticks = int((now_ms - self.last_ms) // LED_PERIOD_MS)
        self.last_ms += ticks * LED_PERIOD_MS
        for _ in range(min(ticks, 64)):
            self.acc = self.target + ((self.acc * 3) >> 2)
        if enabled:  # with ambient off, update() returns before sampling
            self.target = zone_colours(rgba)
        return (self.acc >> 2).astype(np.uint8)


def led_drive(hues: np.ndarray, brightness: float, enabled: bool = True) -> np.ndarray:
    """Smoothed hues -> the 8-bit linear PWM each WS2812 is sent (led_tick)."""
    gamma, _ = driver_tables()
    light = perceptual_to_light(brightness)
    scale = int(light * AMBIENT_SCALE * 1024.0) if enabled else 0
    return ((gamma[hues.astype(np.int64)] * scale) >> 16).astype(np.uint8)


# Where the LEDs sit on the back is assumed until seen: evenly along the top
# edge, a little in from it. The wall and its glow are a look, not a measurement.
WALL = (34, 31, 29)  # a dim, warm wall in a room at night (sRGB)


def wall_image(panel: Image.Image, drive: np.ndarray, margin: float = 0.6,
               reach: float = 0.45, strength: float = 2.2) -> Image.Image:
    """The panel image on a wall lit by its four rear LEDs."""
    pw = panel.width
    m = int(pw * margin)
    w, h = pw + 2 * m, pw + 2 * m
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    wall = (np.array(WALL, dtype=np.float32) / 255.0) ** 2.2
    light = np.zeros((h, w, 3), dtype=np.float32)
    for zone in range(LED_COUNT):
        lx = m + (zone + 0.5) * pw / LED_COUNT
        ly = m + 0.08 * pw
        d2 = ((xs - lx) ** 2 + (ys - ly) ** 2) / (reach * pw) ** 2
        light += (drive[zone].astype(np.float32) / 255.0) * np.exp(-d2)[..., None]
    lit = wall * (0.35 + strength * light / wall.max() * 0.25)
    out = Image.fromarray(encode_srgb(lit))
    # a thin dark bezel, then the panel
    bezel = max(2, pw // 64)
    out.paste((6, 6, 7), (m - bezel, m - bezel, m + pw + bezel, m + pw + bezel))
    out.paste(panel, (m, m))
    return out
