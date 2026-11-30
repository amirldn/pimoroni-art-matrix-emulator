# Design aid: every ROM pixel font, drawn at scale 1, a page a second.
import time

NAMES = sorted(n for n in dir(font) if not n.startswith("_") and n != "load")
fonts = []
for n in NAMES:
    try:
        fonts.append((n, getattr(font, n)))
    except Exception as e:  # noqa: BLE001
        print("skip", n, e)
print("fonts:", [(n, f.height) for n, f in fonts])

PER_PAGE = 4
start = time.ticks_ms()


def update():
    page = (time.ticks_diff(time.ticks_ms(), start) // 1000) % ((len(fonts) + PER_PAGE - 1) // PER_PAGE)
    screen.pen = color.rgb(0, 0, 0)
    screen.clear()
    y = 1
    for n, f in fonts[page * PER_PAGE:(page + 1) * PER_PAGE]:
        screen.font = f
        screen.pen = color.rgb(255, 181, 71)
        screen.text(f"{n} {f.height}", 1, y)
        y += f.height + 1
        screen.pen = color.rgb(220, 220, 220)
        screen.text("BA4291 12:45", 1, y)
        y += f.height + 1
        screen.text("Kind of Blue", 1, y)
        y += f.height + 4
