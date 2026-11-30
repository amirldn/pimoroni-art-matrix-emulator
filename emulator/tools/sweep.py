"""Render every official plugin headless and report which run cleanly.

  .cache/venv/bin/python emulator/tools/sweep.py [-n FRAMES] [names...]

Writes out/sweep/<name>.png, out/sweep/contact.png and out/sweep/report.md.
"""
import argparse
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[2]
OFFICIAL = REPO / "vendor/artmatrix-plugins"
OUT = REPO / "out/sweep"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-n", "--frames", type=int, default=90)
    ap.add_argument("names", nargs="*")
    args = ap.parse_args()
    names = args.names or sorted(d.name for d in OFFICIAL.iterdir() if (d / "__init__.py").is_file())
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in names:
        try:
            proc = subprocess.run([str(REPO / "amx"), "render", name, "-n", str(args.frames),
                                   "-o", str(OUT), "--scale", "2"],
                                  capture_output=True, text=True, timeout=180)
            log = proc.stdout + proc.stderr
        except subprocess.TimeoutExpired:
            log = "TIMEOUT"
        errors = [l for l in log.splitlines()
                  if "Error" in l or "failed" in l or "TIMEOUT" in l or "no frames" in l]
        ms = next((l.split("mean ")[1].split(" ms")[0] for l in log.splitlines() if "mean " in l), "-")
        status = "ok" if not errors and (OUT / f"{name}.png").exists() else "errors"
        rows.append((name, status, ms, errors[-1] if errors else ""))
        print(f"{name:28} {status:7} {ms:>7} ms  {errors[-1] if errors else ''}", flush=True)

    tiles = [(n, OUT / f"{n}.png") for n, *_ in rows if (OUT / f"{n}.png").exists()]
    cols, cell = 8, 256 + 20
    sheet = Image.new("RGB", (cols * 256, ((len(tiles) + cols - 1) // cols) * cell), (0, 0, 0))
    draw = ImageDraw.Draw(sheet)
    for i, (n, p) in enumerate(tiles):
        x, y = (i % cols) * 256, (i // cols) * cell
        sheet.paste(Image.open(p).convert("RGB").resize((256, 256)), (x, y))
        draw.text((x + 4, y + 258), n, fill=(200, 200, 200))
    sheet.save(OUT / "contact.png")

    with open(OUT / "report.md", "w") as f:
        f.write(f"| plugin | status | host ms/frame | last error |\n|---|---|---|---|\n")
        for n, s, ms, e in rows:
            f.write(f"| {n} | {s} | {ms} | {e.replace('|', '/')} |\n")
    ok = sum(1 for r in rows if r[1] == "ok")
    print(f"\n{ok}/{len(rows)} clean; {OUT / 'contact.png'}")


if __name__ == "__main__":
    sys.exit(main())
