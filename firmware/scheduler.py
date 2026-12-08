# What to show next, for a patched firmware main.py (firmware/README.md) and
# the emulator's runner, which share this file so they can't disagree.
#
# Stock firmware gives every plugin a fixed turn in a slideshow. This picks
# instead, from three optional plugin hooks (a plugin with none of them is
# "stock" and just takes its turn in the slideshow, as before):
#
#   background()  called each frame while the plugin is off screen; must not
#                 draw. Lets it keep polling, so it notices it has news.
#   ready()       False when it has nothing to show at all (default True).
#   claim()       how much it wants the screen right now:
#                   3 event    (a new song)
#                   2 visit    (a plane just came into view)
#                   1 ongoing  (music playing)
#                   0.5 ambient (planes still in view after their visit)
#                   0 nothing
#
# The highest claim among ready plugins gets the screen, after a minimum
# dwell so nothing flaps. When nothing claims above 0, stock plugins take
# turns every `delay` seconds; with no stock plugins, the showing one stays.
# Stock firmware ignores all three hooks, so plugins written for this still
# run there.
import time

DWELL_MS = 3000       # least time on screen before a claim can take over


def _call(module, hook, default):
    fn = getattr(module, hook, None)
    if fn is None:
        return default
    try:
        return fn()
    except Exception as e:  # noqa: BLE001  a broken hook mustn't stop the panel
        print("scheduler: %s() failed: %r" % (hook, e))
        return default


def hooked(module):
    return hasattr(module, "claim")


def claim_of(module):
    """The module's claim now: None for a stock plugin, 0 if not ready."""
    if not hooked(module):
        return None
    if not _call(module, "ready", True):
        return 0
    try:
        return float(_call(module, "claim", 0) or 0)
    except (TypeError, ValueError):
        return 0


class Scheduler:
    def __init__(self, delay_s):
        self.delay_ms = int(delay_s * 1000)
        self.since = time.ticks_ms()      # when the showing plugin came on
        self.last_stock = -1              # the slideshow resumes after this one

    def shown(self, now=None):
        """Note that a new plugin just came on screen."""
        self.since = time.ticks_ms() if now is None else now

    def background(self, modules, *showing):
        """background() for every hooked plugin not drawing this frame
        (`showing` are the indexes that are: one, or two during a fade)."""
        for i, (_, module) in enumerate(modules):
            if i not in showing and hasattr(module, "background"):
                _call(module, "background", None)

    def pick(self, modules, current, now=None):
        """The index to show next: `current` to stay, or another to switch."""
        now = time.ticks_ms() if now is None else now
        on_for = time.ticks_diff(now, self.since)
        claims = [claim_of(m) for _, m in modules]
        best, top = current, 0.0
        for i, c in enumerate(claims):
            # strictly higher wins; a tie keeps the earlier, and the showing
            # plugin is checked against `top` below, so it keeps a tie too
            if c is not None and c > top:
                best, top = i, c
        mine = claims[current]

        if top > 0:
            if best == current or (mine is not None and mine >= top):
                return current
            return best if on_for >= DWELL_MS else current

        # nothing claims: the slideshow of stock plugins
        stock = [i for i, c in enumerate(claims) if c is None]
        if not stock:
            return current
        if mine is None:
            self.last_stock = current
            if not (self.delay_ms > 0 and on_for >= self.delay_ms and len(stock) > 1):
                return current
        elif on_for < DWELL_MS:             # a hooked plugin with nothing to show
            return current
        later = [i for i in stock if i > self.last_stock]
        self.last_stock = (later or stock)[0]
        return self.last_stock
