"""check: render a plugin headless once per case and fail on any plugin error.

  ./amx check PLUGIN                      cases from PLUGIN/checks.json, else one plain case
  ./amx check PLUGIN --cases FILE         cases from FILE
  ./amx check PLUGIN --case busy=fixtures/busy,fixtures/common --require 'ok'

A case is fixture folders plus settings, frames, fps, time and brightness, and
what its output must or mustn't contain. Each case writes a strip of frames
sampled across the run to out/checks/<plugin>/<case>.png and its full log
beside it. Exit code 0 only if every case passes. docs/EMULATOR.md, "Checks".
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import deque
from pathlib import Path

HOST = Path(__file__).resolve().parents[1] / "host"
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))
import amx  # noqa: E402
import fixtures  # noqa: E402
import led  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402  (amx's venv; led.py draws with it)

CASE_FILE = "checks.json"
# Per-case keys and their defaults. Top-level keys in a case file override
# these for every case; a case's own keys override those.
DEFAULTS = {
    "fixtures": [],      # folders, layered, first match wins
    "config": {},        # the plugin's settings; api_base={{base}} is added with fixtures
    "frames": 600,
    "fps": 60.0,
    "slowdown": 1.0,     # 1: every frame is exactly 1/fps of plugin time (see docs)
    "at": None,          # pretend UTC time, e.g. "2026-12-18T09:00"
    "brightness": 1.0,   # for the strip only
    "require": [],       # regexes that must match somewhere in the output
    "forbid": [],        # regexes that must not match anywhere in the output
    "max_ms": None,      # budget for update()'s mean real host time over the run, ms
}
TRACEBACK = "Traceback (most recent call last)"
# runtime/run.py PLUGIN_MAX_FAILURES: after this many update() exceptions in a
# row the firmware moves on from the plugin (and stops printing them)
MAX_FAILURES = 5


class CaseError(Exception):
    """A case or case file that can't be run as written."""


# --- cases -----------------------------------------------------------------------

def load_case_file(path: Path) -> dict[str, dict]:
    try:
        spec = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        raise CaseError(f"can't read {path}: {e}")
    cases = spec.pop("cases", None)
    if not isinstance(cases, dict) or not cases:
        raise CaseError(f"{path}: wants a \"cases\" object with at least one case")
    base = path.parent
    shared = _checked(spec, f"{path}")
    out = {}
    for name, case in cases.items():
        case = {**shared, **_checked(case or {}, f"{path}: case {name}")}
        # fixture folders in a case file are relative to the file
        case["fixtures"] = [str((base / d).resolve()) if not Path(d).is_absolute() else d
                            for d in case.get("fixtures", [])]
        out[name] = case
    return out


def _checked(case: dict, where: str) -> dict:
    unknown = set(case) - set(DEFAULTS)
    if unknown:
        raise CaseError(f"{where}: unknown key(s) {', '.join(sorted(unknown))}"
                        f" (known: {', '.join(DEFAULTS)})")
    case = dict(case)
    for key in ("fixtures", "require", "forbid"):
        if isinstance(case.get(key), str):
            case[key] = [case[key]]
    return case


def parse_cli_case(item: str) -> tuple[str, dict]:
    """NAME=dir1,dir2 (relative to the current folder), or NAME= for none."""
    name, eq, dirs = item.partition("=")
    if not name or not eq:
        raise CaseError(f"--case wants NAME=DIR[,DIR...] (or NAME= for no fixtures), not '{item}'")
    return name, {"fixtures": [d for d in dirs.split(",") if d]}


def build_cases(args, plugin: Path) -> dict[str, dict]:
    cases: dict[str, dict] = {}
    file = Path(args.cases) if args.cases else plugin / CASE_FILE
    if args.cases or (not args.case and file.is_file()):
        cases.update(load_case_file(file))
    for item in args.case or []:
        name, case = parse_cli_case(item)
        cases[name] = case
    if not cases:
        cases["plain"] = {}
    # command-line settings: --config/--require/--forbid add to every case,
    # the rest replace the case's value
    extra_config = {}
    for item in args.config or []:
        key, eq, value = item.partition("=")
        if not eq:
            raise CaseError(f"--config wants KEY=VALUE, not '{item}'")
        extra_config[key] = value
    overrides = {k: getattr(args, k) for k in
                 ("frames", "fps", "slowdown", "at", "brightness", "max_ms")
                 if getattr(args, k) is not None}
    if args.only:
        missing = set(args.only) - set(cases)
        if missing:
            raise CaseError(f"no case(s) {', '.join(sorted(missing))}; have {', '.join(cases)}")
        cases = {n: c for n, c in cases.items() if n in args.only}
    final = {}
    for name, case in cases.items():
        if not re.fullmatch(r"[\w.-]+", name):
            raise CaseError(f"case name '{name}': letters, digits, - _ . only (it names a file)")
        merged = {**DEFAULTS, **case, **overrides}
        merged["config"] = {**merged["config"], **extra_config}
        merged["require"] = [*merged["require"], *(args.require or [])]
        merged["forbid"] = [*merged["forbid"], *(args.forbid or [])]
        final[name] = merged
    return final


# --- running one case ----------------------------------------------------------------

def run_case(plugin: Path, name: str, case: dict, out_dir: Path, strip: int,
             scale: int, verbose: bool) -> tuple[bool, str, list[str]]:
    """(passed, one-line summary, detail lines)."""
    config = {k: str(v) for k, v in case["config"].items()}
    server = None
    if case["fixtures"]:
        config.setdefault("api_base", "{{base}}")
        try:
            server = fixtures.FixtureServer([Path(d) for d in case["fixtures"]]).start()
        except fixtures.FixtureError as e:
            return False, f"fixtures: {e}", []
    elif any("{{base}}" in v for v in config.values()):
        return False, "{{base}} in config needs fixtures", []
    if server:
        config = {k: v.replace("{{base}}", server.base) for k, v in config.items()}

    frames = int(case["frames"])
    emu = amx.Emulator([plugin], case["fps"], delay=0, virtual=True, frames=frames,
                       epoch_offset=amx.epoch_offset(case["at"]), configs={plugin.name: config},
                       slowdown=case["slowdown"], echo=verbose)
    emu.log = deque()                  # keep every line, not amx's last 400
    amx.attach_fixtures(emu, server)
    picks = sample_indices(frames, strip)
    samples: list[tuple[int, int, object]] = []
    count, first_ms, last_ms, update_us = 0, None, None, []
    wall = time.monotonic()
    try:
        emu.start()
        while count < frames:
            got = emu.read_frame()
            if got is None:
                break
            header, frame_no, rgba = got
            now_ms = int.from_bytes(header[16:20], "little")
            first_ms = now_ms if first_ms is None else first_ms
            last_ms = now_ms
            update_us.append(int.from_bytes(header[8:12], "little"))
            if count in picks:
                samples.append((frame_no, now_ms - first_ms, rgba.copy()))
            count += 1
        emu.proc.wait(10)
    finally:
        emu.cleanup()                  # stops the fixture server too
    wall = time.monotonic() - wall
    log = list(emu.log)
    (out_dir / f"{name}.log").write_text("\n".join(log) + "\n")

    reasons = failures(log, plugin.name, count, frames, case)
    # the host's real time in update(), from every frame header but the first
    # (render's summary averages only the last 120 frames, so it shifts with
    # whatever the plugin happens to show at the end of the run)
    us = update_us[1:] or update_us
    mean_ms = sum(us) / len(us) / 1000 if us else None
    worst_ms = max(us) / 1000 if us else None
    if mean_ms is not None and case["max_ms"] is not None and mean_ms > float(case["max_ms"]):
        reasons.append(f"host update() mean {mean_ms:.2f} ms > max {float(case['max_ms']):g} ms")

    strip_path = out_dir / f"{name}.png"
    if samples:
        write_strip(samples, strip_path, case["brightness"], scale)
    plugin_s = (last_ms - first_ms) / 1000 if count > 1 else 0
    timing = (f"{count} frames, {plugin_s:.1f} s plugin time in {wall:.1f} s real"
              + (f", update() mean {mean_ms:.2f} ms, max {worst_ms:.2f} ms host"
                 f" (~{mean_ms * amx.SLOWDOWN:.0f} ms device at x{amx.SLOWDOWN:g})"
                 if mean_ms is not None else ""))
    if reasons:
        return False, "; ".join(reasons), excerpt(log) + [f"  log: {out_dir / (name + '.log')}"]
    return True, timing, [f"  strip: {strip_path}"]


def failures(log: list[str], name: str, count: int, frames: int, case: dict) -> list[str]:
    reasons = []
    text = "\n".join(log)
    if f"plugin {name} failed to import" in text or "nothing to run" in text:
        reasons.append("import failed")
    errors = [l for l in log if re.match(rf"plugin {re.escape(name)} update failed \(\d+/", l)]
    if errors:
        reasons.append(f"update() raised ({len(errors)} logged)")
    if any(f"({MAX_FAILURES}/{MAX_FAILURES})" in l for l in errors):
        reasons.append(f"skipped: {MAX_FAILURES} update() failures in a row switch it off")
    tracebacks = text.count(TRACEBACK)
    if tracebacks and not errors and "import failed" not in reasons:
        reasons.append(f"{tracebacks} traceback(s) in the output")
    if count == 0:
        reasons.append("no frames came back")
    elif count < frames:
        reasons.append(f"only {count} of {frames} frames (the emulator stopped early)")
    for pattern in case["require"]:
        if not re.search(pattern, text, re.M):
            reasons.append(f"required /{pattern}/ not in output")
    for pattern in case["forbid"]:
        m = re.search(pattern, text, re.M)
        if m:
            line = text[text.rfind("\n", 0, m.start()) + 1:].split("\n", 1)[0]
            reasons.append(f"forbidden /{pattern}/ in output: {line.strip()[:80]}")
    return reasons


def excerpt(log: list[str], limit: int = 14) -> list[str]:
    """The first traceback with the line before it, or the log's tail."""
    for i, line in enumerate(log):
        if line.startswith(TRACEBACK):
            end = i + 1
            while end < len(log) and log[end].startswith((" ", "\t")):
                end += 1
            return ["  | " + l for l in log[max(0, i - 1):min(end + 1, i + limit)]]
    return ["  | " + l for l in log[-6:]]


# --- the strip ---------------------------------------------------------------------

def sample_indices(frames: int, k: int) -> set[int]:
    if frames <= 0 or k <= 0:
        return set()
    if k == 1 or frames == 1:
        return {frames - 1}
    return {round(i * (frames - 1) / (k - 1)) for i in range(k)}


def write_strip(samples, path: Path, brightness: float, scale: int) -> None:
    """Sampled frames side by side with the LED look, each labelled with its
    frame number and plugin time."""
    tiles = [led.led_image(rgba, brightness, scale=scale).convert("RGB") for _, _, rgba in samples]
    w, h = tiles[0].size
    gap, label = 6, 16
    sheet = Image.new("RGB", (len(tiles) * (w + gap) - gap, h + label), (0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    for i, ((frame_no, t_ms, _), tile) in enumerate(zip(samples, tiles)):
        x = i * (w + gap)
        sheet.paste(tile, (x, 0))
        draw.text((x + 2, h + 3), f"#{frame_no}  {t_ms / 1000:.1f}s", fill=(170, 170, 170))
    sheet.save(path)


# --- command ---------------------------------------------------------------------

def add_arguments(p) -> None:
    p.add_argument("plugin", help="plugin name or folder")
    p.add_argument("--cases", metavar="FILE",
                   help=f"case file (default: PLUGIN/{CASE_FILE} if there and no --case)")
    p.add_argument("--case", action="append", metavar="NAME=DIR[,DIR...]",
                   help="a case with these fixture folders, layered (NAME= for none); repeatable")
    p.add_argument("--only", action="append", metavar="NAME", help="run only this case; repeatable")
    p.add_argument("--config", action="append", metavar="KEY=VALUE",
                   help="a plugin setting, added to every case; {{base}} is the fixture server")
    p.add_argument("--require", action="append", metavar="REGEX",
                   help="fail unless the output matches, added to every case")
    p.add_argument("--forbid", action="append", metavar="REGEX",
                   help="fail if the output matches, added to every case")
    p.add_argument("-n", "--frames", type=int, help=f"frames per case (default {DEFAULTS['frames']})")
    p.add_argument("--fps", type=float, help=f"default {DEFAULTS['fps']:g}")
    p.add_argument("--slowdown", type=float,
                   help=f"default {DEFAULTS['slowdown']:g}: a fixed {1000 / DEFAULTS['fps']:.1f} ms"
                        " of plugin time per frame at 60 fps")
    p.add_argument("--at", metavar="ISO", help="pretend it's this UTC time")
    p.add_argument("--brightness", type=float, help="panel brightness for the strip (default 1)")
    p.add_argument("--max-ms", dest="max_ms", type=float,
                   help="fail if update()'s mean real host time over the run exceeds this (ms)")
    p.add_argument("--strip", type=int, default=8, help="frames in each strip (default 8)")
    p.add_argument("--scale", type=int, default=2, help="pixels per LED in the strip (default 2)")
    p.add_argument("-o", "--out", default="out/checks", help="folder for strips (default out/checks)")
    p.add_argument("-v", "--verbose", action="store_true", help="echo the plugin's output")


def cmd_check(args) -> None:
    plugin = amx.resolve_plugin(args.plugin)
    try:
        cases = build_cases(args, plugin)
    except CaseError as e:
        sys.exit(f"check: {e}")
    out_dir = Path(args.out) / plugin.name
    out_dir.mkdir(parents=True, exist_ok=True)
    width = max(len(n) for n in cases)
    passed = 0
    for name, case in cases.items():
        ok, summary, details = run_case(plugin, name, case, out_dir, args.strip, args.scale,
                                        args.verbose)
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'}  {plugin.name} {name:{width}}  {summary}", flush=True)
        if details and (not ok or args.verbose):
            print("\n".join(details), flush=True)
    failed = len(cases) - passed
    print(f"check {plugin.name}: {passed}/{len(cases)} passed"
          + (f", {failed} failed" if failed else "") + f"; strips in {out_dir}")
    sys.exit(1 if failed else 0)


def main() -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="check", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(ap)
    cmd_check(ap.parse_args())


if __name__ == "__main__":
    main()
