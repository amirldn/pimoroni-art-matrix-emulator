#!/usr/bin/env python3
"""Push files to an Art Matrix, read its log and reboot it over Wi-Fi.

Talks to firmware/devroutes.py, which deploy.sh installs over USB once. The
key is a local file (default ~/.config/artmatrix/devkey, outside any repo);
deploy.sh creates it and puts the same key on the device as /devkey.

  firmware/wifi.py push plugins/planes /lib/plugins/planes   a folder: changed files only
  firmware/wifi.py push my.py /lib/my.py                     one file
  firmware/wifi.py push --reboot plugins/planes /lib/plugins/planes
  firmware/wifi.py log [-f]                                  what the panel printed
  firmware/wifi.py reboot
  firmware/wifi.py rm /lib/plugins/planes/old.py

The panel: --host, or $ARTMATRIX_HOST (e.g. mypanel.local).
"""
import argparse
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KEY_FILE = Path(os.environ.get("ARTMATRIX_KEY_FILE", "~/.config/artmatrix/devkey")).expanduser()
PIECE = 6 * 1024          # raw bytes per request: the device parses each body in one go
SKIP_DIRS = {"__pycache__", "checks", ".git"}
SKIP_SUFFIXES = (".pyc", ".part", ".md")
SKIP_FILES = {"checks.json"}         # the emulator's, not the panel's


def key(create=False):
    if not KEY_FILE.is_file():
        if not create:
            sys.exit(f"wifi: no key at {KEY_FILE}; run firmware/deploy.sh over USB first")
        KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        KEY_FILE.write_text(secrets.token_urlsafe(24) + "\n")
        KEY_FILE.chmod(0o600)
    return KEY_FILE.read_text().strip()


class Panel:
    def __init__(self, host):
        self.base = f"http://{host}"
        self.auth = "Bearer " + key()

    def call(self, path, body=None, timeout=20):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method="GET" if body is None else "POST")
        req.add_header("Authorization", self.auth)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                sys.exit(f"wifi: {path} not found: wrong key, or devroutes not installed (deploy.sh over USB)")
            sys.exit(f"wifi: {path} -> {e.code} {e.read().decode(errors='replace').strip()}")
        except (urllib.error.URLError, TimeoutError) as e:
            sys.exit(f"wifi: can't reach {self.base}: {e}")
        return json.loads(raw) if r.headers.get("Content-Type", "").startswith("application/json") else raw

    def put(self, data, dest):
        offset = 0
        while True:
            piece = data[offset:offset + PIECE]
            last = offset + len(piece) >= len(data)
            reply = self.call("/dev/put", {"path": dest, "offset": offset, "last": last,
                                           "data": base64.b64encode(piece).decode()})
            offset += len(piece)
            if last:
                return reply


def files(src, dest):
    """(local path, device path) for a file or every file under a folder."""
    src = Path(src)
    if src.is_file():
        return [(src, dest)]
    out = []
    for root, dirs, names in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for n in sorted(names):
            if n.startswith(".") or n.endswith(SKIP_SUFFIXES) or n in SKIP_FILES:
                continue
            p = Path(root) / n
            out.append((p, dest.rstrip("/") + "/" + p.relative_to(src).as_posix()))
    return out


def push(panel, src, dest, force=False):
    todo = files(src, dest)
    if not todo:
        sys.exit(f"wifi: nothing to push in {src}")
    have = {} if force else panel.call("/dev/sums", {"paths": [d for _, d in todo]})
    sent = 0
    for local, remote in todo:
        data = local.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if have.get(remote) == digest:
            continue
        reply = panel.put(data, remote)
        if reply.get("sha256") != digest:
            sys.exit(f"wifi: {remote} arrived damaged ({reply})")
        print(f"wifi: {remote} ({len(data)} bytes)")
        sent += 1
    print(f"wifi: {sent} sent, {len(todo) - sent} unchanged")
    return sent


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default=os.environ.get("ARTMATRIX_HOST"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("push")
    p.add_argument("src")
    p.add_argument("dest")
    p.add_argument("--reboot", action="store_true", help="reboot after, if anything changed")
    p.add_argument("--force", action="store_true", help="send every file, changed or not")
    lg = sub.add_parser("log")
    lg.add_argument("-f", "--follow", action="store_true")
    sub.add_parser("reboot")
    rm = sub.add_parser("rm")
    rm.add_argument("path")
    sub.add_parser("key", help="create the local key if missing and print its path")
    a = ap.parse_args()

    if a.cmd == "key":
        key(create=True)
        print(KEY_FILE)
        return
    if not a.host:
        sys.exit("wifi: which panel? --host or $ARTMATRIX_HOST")
    panel = Panel(a.host)
    if a.cmd == "push":
        if push(panel, a.src, a.dest, a.force) and a.reboot:
            panel.call("/dev/reboot", {})
            print("wifi: rebooting")
    elif a.cmd == "reboot":
        panel.call("/dev/reboot", {})
        print("wifi: rebooting")
    elif a.cmd == "rm":
        print(panel.call("/dev/rm", {"path": a.path}))
    elif a.cmd == "log":
        seen = b""
        while True:
            text = panel.call("/dev/log")
            # print what's new since last time: the tail past the overlap
            i = text.rfind(seen[-200:]) + len(seen[-200:]) if seen and seen[-200:] in text else 0
            sys.stdout.write(text[i:].decode(errors="replace"))
            sys.stdout.flush()
            if not a.follow:
                return
            seen = text
            time.sleep(2)


if __name__ == "__main__":
    main()
