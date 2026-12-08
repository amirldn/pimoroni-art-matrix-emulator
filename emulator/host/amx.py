"""amx: run Art Matrix plugins on a Mac.

Plugins run unmodified in MicroPython (the unix port, at the firmware's pinned
commit) with the real PicoVector rasteriser compiled in. This script lays out a
device-shaped filesystem, starts that interpreter, and either shows the frames
in a browser with an LED-panel look, or renders them headless to PNG/GIF.

  ./amx run aurora                    live preview at http://localhost:8128
  ./amx run plugins/planes flipdots   rotate between plugins, like the device
  ./amx render aurora -n 90 --gif out/aurora.gif
  ./amx list                          plugins it can find
  ./amx check mine                    headless checks, cases from mine/checks.json
  ./amx run mine --fixtures fixtures/example --config 'mine.api_base={{base}}'
                                      canned API responses (docs/FIXTURES.md)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import fixtures  # noqa: E402
import led  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
VENDOR = REPO / "vendor"
FIRMWARE = VENDOR / "artmatrix/firmware"
OFFICIAL = VENDOR / "artmatrix-plugins"
OURS = REPO / "plugins"
CACHE = REPO / ".cache"
# One device filesystem per amx process, so a render can't pull the floor out
# from under a live preview
ROOT = CACHE / "devices" / str(os.getpid())
MICROPYTHON = CACHE / "micropython/ports/unix/build-x64/micropython"
RUNNER = REPO / "emulator/runtime/run.py"
VIEWER = Path(__file__).parent / "viewer.html"

FRAME_BYTES = 128 * 128 * 4
HEADER_BYTES = 20
# The device heap is the 8 MB PSRAM (vendor/artmatrix/board/mpconfigboard.h:39).
# This build is 64-bit with boxed floats (MICROPY_OBJ_REPR_A) where the device is
# 32-bit with inline floats (REPR_C), so objects take about twice the room:
# 16 MB here is roughly the device's 8. A guide, not a guarantee.
HEAPSIZE = "16M"
# The RP2350 runs plugins about this many times slower than the host. Measured
# with the bench (docs/EMULATOR.md, "Calibrating") against an M1 Pro: vector
# 21.3 ms on the device vs 0.34 ms here (K 62), python 28.5 vs 0.71 (K 40),
# blit 3.2 vs 0.02. Drawing dominates most plugins, so the vector K. Another
# host wants its own measurement.
SLOWDOWN = 62.0


# --- plugins and the device filesystem ---------------------------------------

def plugin_dirs() -> list[Path]:
    """Where plugins are looked up by name: ./plugins (a project that keeps this
    emulator as a submodule), this repo's plugins/, then the official ones."""
    dirs = [Path.cwd() / "plugins", OURS, OFFICIAL]
    return list(dict.fromkeys(d.resolve() for d in dirs if d.is_dir()))


def resolve_plugin(spec: str) -> Path:
    for candidate in (Path(spec), *(d / spec for d in plugin_dirs())):
        if (candidate / "__init__.py").is_file():
            return candidate.resolve()
    looked = ", ".join(str(d) for d in plugin_dirs())
    sys.exit(f"amx: no plugin '{spec}' (looked for a folder, then in {looked})")


def list_plugins() -> list[tuple[str, Path, dict]]:
    found = []
    for base in plugin_dirs():
        for d in sorted(base.iterdir()):
            if (d / "__init__.py").is_file():
                try:
                    meta = json.loads((d / "package.json").read_text())
                except (OSError, ValueError):
                    meta = {}
                found.append((d.name, d, meta))
    return found


def parse_configs(items: list[str]) -> dict[str, dict[str, str]]:
    """--config plugin.key=value, stored as the web form would (strings)."""
    configs: dict[str, dict[str, str]] = {}
    for item in items or []:
        key, _, value = item.partition("=")
        plugin, _, field = key.partition(".")
        if not field:
            sys.exit(f"amx: --config wants plugin.key=value, not '{item}'")
        configs.setdefault(plugin, {})[field] = value
    return configs


def prepare_root(plugins: list[Path], configs: dict[str, dict[str, str]]) -> None:
    """Lay out a filesystem like the device's LittleFS + ROMFS (see docs/EMULATOR.md)."""
    if ROOT.exists():
        shutil.rmtree(ROOT)
    (ROOT / "lib/plugins").mkdir(parents=True)
    # roots left behind by amx processes that died without cleaning up
    for old in ROOT.parent.iterdir():
        if old != ROOT and old.name.isdigit() and not _alive(int(old.name)):
            shutil.rmtree(old, ignore_errors=True)
    links = {
        "rom": VENDOR / "artmatrix/romfs",               # /rom/fonts/*.ppf
        "frozen": VENDOR / "artmatrix/modules/python",   # what the firmware freezes
        "emu": REPO / "emulator/runtime",                # our shims, first on sys.path
        "assets": FIRMWARE / "assets",
        "defaults": FIRMWARE / "defaults",
    }
    for name, target in links.items():
        (ROOT / name).symlink_to(target)
    for module in (FIRMWARE / "lib").glob("*.py"):
        (ROOT / "lib" / module.name).symlink_to(module)
    # our firmware's scheduler (firmware/README.md), where the patched main.py
    # finds it on the device
    (ROOT / "lib/scheduler.py").symlink_to(REPO / "firmware/scheduler.py")

    defaults = (FIRMWARE / "defaults/config.py").read_text()
    names = [p.name for p in plugins]
    (ROOT / "config.py").write_text(
        defaults.replace("provisioned = False", "provisioned = True")
        + f"\n# written by amx\nplugins = {names!r}\n")

    for src in plugins:
        dst = ROOT / "lib/plugins" / src.name
        # copied, not linked: plugins may write config.json or caches beside themselves
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", "config.json"))
        if src.name in configs:
            (dst / "config.json").write_text(json.dumps(configs[src.name]))
        elif (src / "config.json").is_file():
            shutil.copy(src / "config.json", dst / "config.json")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def ensure_built() -> None:
    if not MICROPYTHON.is_file():
        sys.exit("amx: the emulator isn't built yet. Run: ./amx build")


# --- the MicroPython process ---------------------------------------------------

class Emulator:
    """One MicroPython process running plugins; frames come back over a pipe."""

    def __init__(self, plugins: list[Path], fps: float, delay: float, virtual: bool,
                 frames: int, epoch_offset: int, configs: dict, slowdown: float = 1.0,
                 echo: bool = True):
        self.slowdown = slowdown
        self.plugins, self.fps, self.delay = plugins, fps, delay
        self.virtual, self.frames, self.epoch_offset = virtual, frames, epoch_offset
        self.configs, self.echo = configs, echo
        self.log: deque[str] = deque(maxlen=400)
        self.lock = threading.Condition()
        self.latest: bytes | None = None     # header + composited RGBA + 12 bytes of LED hues
        self.ambient = led.Ambient()
        self.frame_no = -1
        self.update_us = deque(maxlen=120)
        self.proc: subprocess.Popen | None = None
        self.generation = 0
        self.fixtures: fixtures.FixtureServer | None = None

    def start(self) -> None:
        ensure_built()
        prepare_root(self.plugins, self.configs)
        if self.fixtures:
            self.fixtures.reset()   # a reload replays sequences from their first step
        read_fd, write_fd = os.pipe()
        cmd = [str(MICROPYTHON), "-X", f"heapsize={HEAPSIZE}", str(RUNNER), str(ROOT),
               str(write_fd), str(self.fps), "1" if self.virtual else "0",
               str(self.frames), str(self.delay), str(self.epoch_offset), str(self.slowdown),
               *[p.name for p in self.plugins]]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, pass_fds=(write_fd,))
        os.close(write_fd)
        self.generation += 1
        self.ambient = led.Ambient()
        self.frames_in = os.fdopen(read_fd, "rb", buffering=1 << 20)
        threading.Thread(target=self._read_log, args=(self.proc,), daemon=True).start()

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(2)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def cleanup(self) -> None:
        self.stop()
        if self.fixtures:
            self.fixtures.stop()
        shutil.rmtree(ROOT, ignore_errors=True)

    def restart(self) -> None:
        self.stop()
        self._say("--- reloading ---")
        self.start()
        threading.Thread(target=self.pump, daemon=True).start()

    def send(self, line: str) -> None:
        if self.proc and self.proc.poll() is None and self.proc.stdin:
            try:
                self.proc.stdin.write((line.strip() + "\n").encode())
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass

    def _say(self, line: str) -> None:
        self.log.append(line)
        if self.echo:
            print(line, flush=True)

    def _read_log(self, proc: subprocess.Popen) -> None:
        for raw in proc.stdout:
            self._say(raw.decode(errors="replace").rstrip())

    def read_frame(self):
        """Next frame as (header bytes, composited RGBA ndarray), or None at the end."""
        header = self.frames_in.read(HEADER_BYTES)
        if len(header) < HEADER_BYTES:
            return None
        assert header[:4] == b"AMXF", header
        frame_no = int.from_bytes(header[4:8], "little")
        update_us = int.from_bytes(header[8:12], "little")
        blend = header[12]
        s0 = np.frombuffer(self.frames_in.read(FRAME_BYTES), np.uint8).reshape(128, 128, 4)
        rgba = s0
        if 0 < blend < 255:
            s1 = np.frombuffer(self.frames_in.read(FRAME_BYTES), np.uint8).reshape(128, 128, 4)
            rgba = led.blend(s0, s1, blend)
        self.update_us.append(update_us)
        now_ms = int.from_bytes(header[16:20], "little")
        self.hues = self.ambient.frame(rgba, now_ms, enabled=bool(header[14]))
        return header, frame_no, rgba

    def pump(self) -> None:
        gen = self.generation
        while gen == self.generation:
            got = self.read_frame()
            if got is None:
                break
            header, frame_no, rgba = got
            with self.lock:
                self.latest = header + rgba.tobytes() + self.hues.tobytes()
                self.frame_no += 1
                self.lock.notify_all()


# --- live preview ---------------------------------------------------------------

COMMAND = re.compile(r"(B SW_(A|B|C|USER) [01]|N|S \d{1,5})")


def make_handler(emu: Emulator, info: dict, port: int):
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
    origins = {f"http://{h}" for h in hosts}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _trusted(self) -> bool:
            # Only this page may drive the emulator: refuse other Host names (DNS
            # rebinding) and cross-site POSTs (another tab posting to localhost).
            if self.headers.get("Host") not in hosts:
                return False
            origin = self.headers.get("Origin")
            return self.command == "GET" or origin is None or origin in origins

        def _send(self, body: bytes, kind: str, code: int = 200):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if not self._trusted():
                return self._send(b"forbidden", "text/plain", 403)
            path, _, query = self.path.partition("?")
            if path == "/":
                self._send(VIEWER.read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/info":
                us = list(emu.update_us)
                body = dict(info, update_ms=(sum(us) / len(us) / 1000) if us else None,
                            log=list(emu.log)[-80:])
                self._send(json.dumps(body).encode(), "application/json")
            elif path == "/api/frame":
                after = int(query.split("=")[1]) if query.startswith("after=") else -1
                with emu.lock:
                    emu.lock.wait_for(lambda: emu.frame_no > after, timeout=0.5)
                    data, n = emu.latest, emu.frame_no
                if data is None:
                    self._send(b"", "application/octet-stream", 204)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("X-Frame", str(n))
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(data)
            else:
                self._send(b"not found", "text/plain", 404)

        def do_POST(self):
            if not self._trusted():
                return self._send(b"forbidden", "text/plain", 403)
            length = min(int(self.headers.get("Content-Length") or 0), 64)
            body = self.rfile.read(length).decode(errors="replace").strip()
            if self.path == "/api/input":
                if not COMMAND.fullmatch(body):
                    return self._send(b"bad command", "text/plain", 400)
                emu.send(body)
            elif self.path == "/api/reload":
                emu.restart()
            self._send(b"ok", "text/plain")

    return Handler


def watch(emu: Emulator, dirs: list[Path]) -> None:
    """Reload when a plugin's files change: the edit-and-look loop."""
    def snapshot():
        return {f: f.stat().st_mtime for d in dirs for f in d.rglob("*")
                if f.is_file() and "__pycache__" not in f.parts and f.name != "config.json"}
    before = snapshot()
    while True:
        time.sleep(0.5)
        now = snapshot()
        if now != before:
            before = now
            emu.restart()


def start_fixtures(args) -> fixtures.FixtureServer | None:
    """The fixture server for --fixtures, or None. With one running, {{base}} in a
    --config value becomes its address, e.g. --config 'mine.api_base={{base}}'."""
    configs = args.config or []
    if not args.fixtures:
        if any("{{base}}" in c for c in configs):
            sys.exit("amx: {{base}} in --config needs --fixtures DIR")
        return None
    try:
        server = fixtures.FixtureServer([Path(f) for f in args.fixtures], args.fixtures_port).start()
    except fixtures.FixtureError as e:
        sys.exit(f"amx: {e}")
    moved = "" if server.port == args.fixtures_port else f" (port {args.fixtures_port} was busy)"
    print(f"amx: fixtures from {', '.join(args.fixtures)} at {server.base}{moved}", flush=True)
    args.config = [c.replace("{{base}}", server.base) for c in configs]
    return server


def attach_fixtures(emu: Emulator, server: fixtures.FixtureServer | None) -> None:
    """Request log lines go to the run's output, beside the plugin's own."""
    if server:
        emu.fixtures = server
        server.log = emu._say


def cmd_run(args) -> None:
    plugins = [resolve_plugin(p) for p in args.plugins]
    server = start_fixtures(args)
    emu = Emulator(plugins, args.fps, args.delay, virtual=False, frames=0,
                   epoch_offset=epoch_offset(args.at), configs=parse_configs(args.config),
                   slowdown=args.slowdown)
    attach_fixtures(emu, server)
    emu.start()
    threading.Thread(target=emu.pump, daemon=True).start()
    if not args.no_watch:
        threading.Thread(target=watch, args=(emu, plugins), daemon=True).start()
    gamma, oe = led.driver_tables()
    info = {"plugins": [p.name for p in plugins], "fps": args.fps,
            "gamma": gamma.tolist(), "oe": oe, "brightness": args.brightness,
            "slowdown": args.slowdown}
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(emu, info, args.port))
    url = f"http://localhost:{args.port}/"
    print(f"amx: {', '.join(info['plugins'])} at {url}  (Ctrl-C to stop)", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        emu.cleanup()


# --- headless ------------------------------------------------------------------

def cmd_render(args) -> None:
    plugins = [resolve_plugin(p) for p in args.plugins]
    server = start_fixtures(args)
    emu = Emulator(plugins, args.fps, args.delay, virtual=True, frames=args.frames,
                   epoch_offset=epoch_offset(args.at), configs=parse_configs(args.config),
                   slowdown=args.slowdown, echo=not args.quiet)
    attach_fixtures(emu, server)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    emu.start()

    def look(rgba):
        if args.raw:
            img = led.flat_image(rgba, args.scale)
        else:
            img = led.led_image(rgba, args.brightness, scale=args.scale)
        if args.wall:
            img = led.wall_image(img, led.led_drive(emu.hues, args.brightness, bool(header[14])))
        return img

    gif_frames, last, count = [], None, 0
    for _ in range(args.frames):
        got = emu.read_frame()
        if got is None:
            break
        header, frame_no, rgba = got
        last, count = rgba, count + 1
        if args.every and frame_no % args.every == 0:
            look(rgba).save(out / f"{plugins[0].name}-{frame_no:05d}.png")
        if args.gif and frame_no % args.gif_step == 0:
            gif_frames.append(look(rgba))
    emu.proc.wait()
    emu.cleanup()
    if last is None:
        sys.exit("amx: no frames came back (see the log above)")
    stem = "+".join(p.name for p in plugins)
    look(last).save(out / f"{stem}.png")
    led.flat_image(last).save(out / f"{stem}-raw.png")
    if args.gif:
        gif = Path(args.gif)
        gif.parent.mkdir(parents=True, exist_ok=True)
        gif_frames[0].save(gif, save_all=True, append_images=gif_frames[1:], loop=0,
                           duration=round(1000 * args.gif_step / args.fps), optimize=False)
        print(f"amx: wrote {gif}")
    us = list(emu.update_us)
    print(f"amx: {count} frames, host update() mean {sum(us) / max(1, len(us)) / 1000:.2f} ms"
          f" (recent frames);"
          f" last frame in {out / (stem + '.png')}")


def epoch_offset(at: str | None) -> int:
    if not at:
        return 0
    when = datetime.fromisoformat(at)
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return int(when.timestamp() - time.time())


def cmd_list(_args) -> None:
    for name, path, meta in list_plugins():
        where = "official" if path.parent == OFFICIAL.resolve() else "local"
        print(f"{name:28} {where:9} {meta.get('category', ''):15} {meta.get('description', '')}")


def cmd_build(_args) -> None:
    subprocess.run([str(REPO / "emulator/build.sh")], check=True)


def check_tool():
    """emulator/tools/check.py, sharing this module rather than importing a second copy."""
    sys.modules.setdefault("amx", sys.modules[__name__])
    sys.path.insert(0, str(REPO / "emulator/tools"))
    import check
    return check


def main() -> None:
    ap = argparse.ArgumentParser(prog="amx", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("plugins", nargs="+", help="plugin names or folders")
        p.add_argument("--fps", type=float, default=60, help="frame-rate cap (default 60)")
        p.add_argument("--slowdown", type=float, default=SLOWDOWN,
                       help=f"device is this many times slower than the host (default {SLOWDOWN:g},"
                            " an estimate; 1 = host speed)")
        p.add_argument("--delay", type=float, default=10, help="seconds per plugin when rotating")
        p.add_argument("--config", action="append", metavar="PLUGIN.KEY=VALUE",
                       help="settings, as the plugin's config.html would save them")
        p.add_argument("--at", metavar="ISO", help="pretend it's this UTC time, e.g. 2026-12-18T09:00")
        p.add_argument("--brightness", type=float, default=1.0, help="panel brightness 0-1")
        p.add_argument("--fixtures", metavar="DIR", action="append",
                       help="serve canned API responses from DIR (repeat to layer folders,"
                            " first match wins); {{base}} in --config is its address"
                            " (docs/FIXTURES.md)")
        p.add_argument("--fixtures-port", type=int, default=fixtures.DEFAULT_PORT,
                       help=f"port for --fixtures (default {fixtures.DEFAULT_PORT}; any free"
                            " one if that's busy)")

    p = sub.add_parser("run", help="live preview in the browser")
    common(p)
    p.add_argument("--port", type=int, default=8128)
    p.add_argument("--no-open", action="store_true", help="don't open a browser")
    p.add_argument("--no-watch", action="store_true", help="don't reload on file changes")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("render", help="headless: frames to PNG/GIF on a virtual clock")
    common(p)
    p.add_argument("-n", "--frames", type=int, default=60)
    p.add_argument("-o", "--out", default="out", help="folder for PNGs (default out/)")
    p.add_argument("--gif", help="also write an animated GIF here")
    p.add_argument("--gif-step", type=int, default=1, help="keep every Nth frame in the GIF")
    p.add_argument("--every", type=int, default=0, help="also save every Nth frame as PNG")
    p.add_argument("--scale", type=int, default=4, help="pixels per LED (default 4)")
    p.add_argument("--raw", action="store_true", help="plain framebuffer, no LED look")
    p.add_argument("--wall", action="store_true", help="show the frame on a wall lit by its rear LEDs")
    p.add_argument("-q", "--quiet", action="store_true", help="don't echo plugin output")
    p.set_defaults(fn=cmd_render)

    p = sub.add_parser("check", help="headless checks: render each case, fail on plugin errors",
                       description="Render a plugin once per case (fixtures + settings) and fail"
                                   " on import errors, update() exceptions, missing frames,"
                                   " output patterns or a time budget. docs/EMULATOR.md, Checks.")
    check_tool().add_arguments(p)
    p.set_defaults(fn=lambda a: check_tool().cmd_check(a))

    sub.add_parser("list", help="plugins it can find").set_defaults(fn=cmd_list)
    sub.add_parser("build", help="build the emulator's MicroPython").set_defaults(fn=cmd_build)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
