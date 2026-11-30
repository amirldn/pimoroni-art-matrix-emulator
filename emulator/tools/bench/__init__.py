# Calibration bench: fixed workloads, timed frame by frame, the same on the
# device and in the emulator (docs/EMULATOR.md, "Calibrating against the
# device").
#
# Each workload runs for FRAMES frames (after WARMUP untimed ones), then one
# line goes to the console, e.g.
#   bench vector: 12.3 ms/frame (n=120, min 11.9, max 14.0)
# and the next workload starts; after the last, it starts again. Only the
# workload is timed, not the status text drawn over it.
#
# Everything is fixed: sizes, loop counts, the cover art (drawn at import),
# and the disc's angle (a function of the frame number, not of the clock), so
# the device and the host do exactly the same work.
#
# Timing is time.ticks_us(). On the device that's the hardware microsecond
# timer. In the emulator under `amx render` it's the virtual clock, which
# inside a frame runs at --slowdown times real time: at --slowdown 1 these
# numbers are real host time, at the default they are the host's estimate of
# the device. Under `amx run` it's the real host clock whatever --slowdown is.
import gc
import time

FRAMES = 120
WARMUP = 2
PY_LOOPS = 1000

BLACK = color.rgb(0, 0, 0)
WHITE = color.rgb(255, 255, 255)
SOFT = color.rgb(190, 190, 200)
DIM = color.rgb(120, 120, 135)
ACCENT = (250, 120, 60)


# --- vector: the now-playing disc (design/vinyl) ------------------------------

def make_cover():
    # A stand-in album cover: 160 px, a gradient, a sun, stripes, hills, text.
    c = image(160, 160)
    c.antialias = image.X4
    top, bot, sun = color.rgb(40, 10, 90), color.rgb(250, 90, 60), color.rgb(255, 210, 60)
    c.pen = brush.gradient(brush.LINEAR, 0, 0, 0, 160, [(0, top), (1, bot)])
    c.shape(shape.rectangle(0, 0, 160, 160))
    c.pen = sun
    c.shape(shape.circle(80, 70, 42))
    c.pen = bot
    for i in range(5):
        c.shape(shape.rectangle(30, 80 + i * 9, 100, 2 + i))
    c.pen = color.rgb(20, 10, 40)
    c.shape(shape.custom([vec2(x, y) for x, y in (
        (0, 160), (0, 120), (40, 100), (75, 125), (115, 95), (160, 118), (160, 160))]))
    c.font = rom_font.absolute
    c.pen = WHITE
    w, _ = c.measure_text("TIDES")
    c.text("TIDES", (160 - w) / 2, 136)
    return c


COVER = make_cover()


def vector(frame):
    cx, cy, r = 64, 64, 64
    angle = (frame * 2) % 360
    screen.pen = BLACK
    screen.clear()
    # the cover fills a circle, rotated about the centre
    k = (2 * r) / COVER.width
    m = mat3().translate(cx, cy).rotate(angle).scale(k, k).translate(-COVER.width / 2, -COVER.height / 2)
    screen.pen = brush.image(COVER, m, image.BILINEAR)
    screen.shape(shape.circle(cx, cy, r))
    # sheen, hub, spindle
    screen.pen = color.rgb(255, 255, 255, 38)
    screen.shape(shape.pie(cx, cy, r, 300, 330))
    screen.shape(shape.pie(cx, cy, r, 120, 150))
    screen.pen = color.rgb(20, 20, 24, 200)
    screen.shape(shape.circle(cx, cy, r * 0.30))
    screen.pen = color.rgb(220, 220, 230, 90)
    screen.shape(shape.circle(cx, cy, r * 0.30).stroke(1.5))
    screen.shape(shape.circle(cx, cy, r * 0.17).stroke(1))
    screen.pen = BLACK
    screen.shape(shape.circle(cx, cy, r * 0.09))
    # rim progress, two thirds played
    a = 240
    screen.shape(shape.arc(cx, cy, r - 5.5, r, 0, 360))
    screen.pen = color.rgb(ACCENT[0] * 3 // 10, ACCENT[1] * 3 // 10, ACCENT[2] * 3 // 10)
    screen.shape(shape.arc(cx, cy, r - 4, r, 0, 360))
    screen.pen = color.rgb(*ACCENT)
    screen.shape(shape.arc(cx, cy, r - 4, r, 0, a))
    screen.pen = WHITE
    screen.shape(shape.arc(cx, cy, r - 4, r, a - 3, a))
    # the track card, fully up: an alpha panel and three lines of pixel text
    y = 84
    screen.pen = color.rgb(0, 0, 0, 215)
    screen.shape(shape.rounded_rectangle(4, y, 120, 40, 5))
    screen.pen = color.rgb(*ACCENT)
    screen.shape(shape.rounded_rectangle(8, y + 5, 2, 30, 1))
    screen.font = rom_font.nope
    screen.pen = WHITE
    screen.text("Neon tides", 14, y + 3)
    screen.font = rom_font.sins
    screen.pen = SOFT
    screen.text("Harbour Lights", 14, y + 16)
    screen.pen = DIM
    screen.text("Night Shift", 14, y + 27)


# --- python: interpreter only, no drawing --------------------------------------

def _mix(a, b):
    return (a ^ (b << 3)) & 0xFFFF


def python(frame):
    # Small ints only (under 2**30, so no bignums on the 32-bit device), a
    # float multiply-add, list and dict work and a function call per pass.
    acc = 7
    xs = []
    d = {}
    f = 0.0
    for i in range(PY_LOOPS):
        acc = (acc * 31 + i) % 100003
        f = f * 0.5 + i * 0.25
        xs.append(acc)
        d[i & 63] = d.get(i & 63, 0) + acc
        acc += _mix(i, acc)
    xs.sort()
    return acc + xs[len(xs) // 2] + len(d) + int(f)


# --- blit: a 128x104 image, as a map-style plugin would draw each frame --------

def make_map():
    m = image(128, 104)
    m.antialias = image.X4
    m.pen = brush.gradient(brush.LINEAR, 0, 0, 128, 104,
                           [(0, color.rgb(10, 30, 60)), (1, color.rgb(20, 70, 50))])
    m.shape(shape.rectangle(0, 0, 128, 104))
    m.pen = color.rgb(60, 90, 120)
    for i in range(0, 128, 16):
        m.shape(shape.line(i, 0, i, 104, 1))
    for j in range(0, 104, 16):
        m.shape(shape.line(0, j, 128, j, 1))
    m.pen = color.rgb(200, 200, 80)
    m.shape(shape.circle(64, 52, 30).stroke(2))
    return m


MAP = make_map()
MAP_AT = vec2(0, 12)


def blit(frame):
    screen.pen = BLACK
    screen.clear()
    screen.blit(MAP, MAP_AT)


# --- the bench -------------------------------------------------------------------

WORKLOADS = (("vector", vector), ("python", python), ("blit", blit))
results = {}          # name -> mean ms of the last complete run
current = 0
frame = 0
total = 0             # us over the timed frames so far
lo = hi = 0


def ms(x):
    return ("%.2f" if x < 10 else "%.1f") % x


def status(name, n):
    # drawn after the timer stops, so it isn't counted
    screen.font = rom_font.sins
    screen.pen = color.rgb(0, 0, 0, 170)
    screen.shape(shape.rectangle(0, 0, 128, 22))
    screen.pen = WHITE
    screen.text("%s %s ms" % (name, ms(total / n / 1000)) if n else name + " ...", 2, 1)
    screen.pen = SOFT
    screen.text("  ".join(w[0] + " " + ms(results[w]) for w, _ in WORKLOADS if w in results), 2, 11)


def update():
    global current, frame, total, lo, hi
    name, work = WORKLOADS[current]
    if frame == 0:
        gc.collect()  # every workload starts from the same heap state
        total = 0
    t0 = time.ticks_us()
    work(frame)
    us = time.ticks_diff(time.ticks_us(), t0)
    n = frame - WARMUP + 1
    if n >= 1:
        total += us
        lo = us if n == 1 else min(lo, us)
        hi = us if n == 1 else max(hi, us)
    if name == "python":
        screen.pen = BLACK
        screen.clear()
    status(name, max(0, n))
    frame += 1
    if n == FRAMES:
        results[name] = total / FRAMES / 1000
        print("bench %s: %.2f ms/frame (n=%d, min %.2f, max %.2f)"
              % (name, results[name], FRAMES, lo / 1000, hi / 1000))
        current = (current + 1) % len(WORKLOADS)
        frame = 0
