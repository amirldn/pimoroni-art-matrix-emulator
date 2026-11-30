# Design aid: how colour ramps survive the panel. Each row is a ramp from 0 to
# full in one hue; run it with ./amx run design/swatches and drag the
# brightness slider down to see where the low end turns to dithered sparkle.
HUES = [
    (255, 255, 255), (255, 165, 38), (159, 230, 255), (30, 80, 200),
    (255, 59, 59), (120, 220, 140), (200, 120, 255), (255, 214, 120),
]
STEPS = 16
CELL = 128 // STEPS


def update():
    screen.pen = color.rgb(0, 0, 0)
    screen.clear()
    rows = len(HUES)
    h = 128 // rows
    for r, (cr, cg, cb) in enumerate(HUES):
        for s in range(STEPS):
            # value runs 0..255 in equal 8-bit steps, as a plugin would write it
            k = s / (STEPS - 1)
            screen.pen = color.rgb(int(cr * k), int(cg * k), int(cb * k))
            screen.rectangle(s * CELL, r * h, CELL - 1, h - 2)
