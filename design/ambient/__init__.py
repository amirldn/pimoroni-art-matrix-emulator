# Design aid: steering the four rear LEDs. Each LED takes the hue of the lit
# pixels (any channel > 16) in its zone: the top 32 rows, in four 32 px columns
# (docs/DESIGN.md, "The rear glow"). Alternates every 4 s between
#   blocks:   a colour block per zone, hues turning, so panel and wall agree
#   steering: a black panel with one dim pixel per zone at the top edge,
#             which is all it takes to light that LED in full colour
import time

start = time.ticks_ms()


def hue(h, v):
    # h 0-1 round the wheel, at value v (0-255)
    return color.hsv(int(h * 255) % 256, 255, v)


def update():
    t = time.ticks_diff(time.ticks_ms(), start) / 1000
    screen.pen = color.rgb(0, 0, 0)
    screen.clear()
    steering = int(t // 4) % 2 == 1
    for zone in range(4):
        h = t / 6 + zone / 4
        if steering:
            # one pixel, a shade above the cut-off: barely visible on the panel
            screen.pen = hue(h, 24)
            screen.put(zone * 32 + 16, 0)
        else:
            screen.pen = hue(h, 255)
            screen.shape(shape.rounded_rectangle(zone * 32 + 3, 3, 26, 26, 5))
    screen.font = rom_font.sins
    screen.pen = color.rgb(200, 200, 200)
    label = "one pixel per zone" if steering else "a block per zone"
    w, _ = screen.measure_text(label)
    screen.text(label, (128 - w) / 2, 100)
