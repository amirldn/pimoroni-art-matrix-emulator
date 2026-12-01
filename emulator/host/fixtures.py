"""A local HTTP server that stands in for the web APIs a plugin calls.

It serves canned responses from a fixture folder, by request path and method,
so a plugin can be run against "playing", "rate-limited", "empty sky" and so on
without touching the real services. amx starts it with --fixtures DIR; it can
also run on its own for poking with curl:

  python3 emulator/host/fixtures.py fixtures/example [more folders] --port 8129

The folder layout, sidecars and sequences are described in docs/FIXTURES.md.
Python 3 standard library only.
"""

from __future__ import annotations

import argparse
import errno
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

DEFAULT_PORT = 8129
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")
WILDCARD = "_"       # a folder or file stem named _ matches any one path segment
TYPES = {
    ".json": "application/json", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".png": "image/png", ".gif": "image/gif", ".txt": "text/plain; charset=utf-8",
    ".html": "text/html; charset=utf-8",
}
TEXT = {".json", ".txt", ".html"}           # bodies that get {{...}} substituted
PLACEHOLDER = re.compile(r"\{\{(base|now_ms|step_ms)\}\}")


class FixtureError(Exception):
    """A fixture folder that can't be served as written."""


class Fixtures:
    """Request path + method -> response, read from fixture folders on each
    request, so edits apply without a restart. Folders are searched in order,
    first match wins. Sequence positions live here."""

    def __init__(self, roots: list[Path]):
        self.roots = [Path(r).resolve() for r in roots]
        for given, root in zip(roots, self.roots):
            if not root.is_dir():
                raise FixtureError(f"no fixture folder {given}")
        self.lock = threading.Lock()
        self.steps: dict[Path, list] = {}     # sidecar -> [step index, served in step, step start]
        self.started = time.monotonic()

    def reset(self) -> None:
        """Back to the first step of every sequence (amx calls this on reload)."""
        with self.lock:
            self.steps.clear()
            self.started = time.monotonic()

    # --- routing -----------------------------------------------------------

    def _route(self, method: str, segments: list[str]):
        """(root, body file or None, sidecar or None) for a request, or None.

        Each segment but the last names a folder, exactly or via a folder
        named _. The last names files in that folder: NAME.ext, NAME.METHOD.ext
        and their sidecars NAME[.METHOD].meta.json, with _ as the wildcard
        stem. Exact beats wildcard, and a method-specific file beats a plain
        one."""
        def walk(folder: Path, rest: list[str]):
            if len(rest) == 1:
                return pick(folder, rest[0])
            for name in (rest[0], WILDCARD):
                sub = folder / name
                if name and sub.is_dir():
                    found = walk(sub, rest[1:])
                    if found:
                        return found
            return None

        def pick(folder: Path, last: str):
            for stem in (last, WILDCARD):
                found = {}                        # (method or "", "body"/"meta") -> file
                for f in folder.iterdir():
                    if not f.is_file():
                        continue
                    if f.name == stem:
                        found.setdefault(("", "body"), f)
                        continue
                    if not f.name.startswith(stem + "."):
                        continue
                    parts = f.name[len(stem) + 1:].split(".")
                    tag = parts[0] if parts[0] in METHODS else ""
                    rest = parts[1:] if tag else parts
                    kind = "meta" if rest == ["meta", "json"] else "body" if len(rest) == 1 else None
                    if kind:
                        found[(tag, kind)] = f
                for tag in (method, ""):
                    body, meta = found.get((tag, "body")), found.get((tag, "meta"))
                    if body or meta:
                        return body, meta
            return None

        if not segments or any(s in ("", ".", "..") or "/" in s for s in segments):
            return None
        for root in self.roots:
            found = walk(root, segments)
            if found:
                return (root, *found)
        return None

    # --- responses -----------------------------------------------------------

    def _step(self, meta: Path, spec: dict) -> tuple[dict, str, float]:
        """The sequence step to serve now, a label like '2/3', and seconds since
        that step began. Counts this request against the step."""
        seq = spec["sequence"]
        if not isinstance(seq, list) or not seq or not all(isinstance(s, dict) for s in seq):
            raise FixtureError(f"{meta}: 'sequence' wants a non-empty list of objects")
        loop = bool(spec.get("loop"))
        now = time.monotonic()
        with self.lock:
            state = self.steps.setdefault(meta, [0, 0, now])
            state[0] = min(state[0], len(seq) - 1)    # the file may have shrunk since
            for _ in range(len(seq)):
                step = seq[state[0]]
                last = state[0] == len(seq) - 1
                used = ("times" in step and state[1] >= step["times"]) or \
                       ("seconds" in step and state[1] and now - state[2] >= step["seconds"])
                if not used or (last and not loop):
                    break
                state[:] = [0 if last else state[0] + 1, 0, now]
            if state[1] == 0:
                state[2] = now
            state[1] += 1
            return seq[state[0]], f"{state[0] + 1}/{len(seq)}", now - state[2]

    def respond(self, method: str, raw_path: str, host: str | None, base_default: str):
        """(status, headers, body bytes, log note) for one request."""
        path = raw_path.split("?", 1)[0].split("#", 1)[0]        # query strings are ignored
        segments = [unquote(s) for s in path.split("/")[1:]]
        if segments and segments[-1] == "":
            segments = segments[:-1]
        found = self._route(method, segments)
        if not found:
            return 404, {"Content-Type": "text/plain"}, b"no fixture\n", "no fixture"
        root, body_file, meta = found
        spec = {}
        if meta:
            try:
                spec = json.loads(meta.read_text())
            except ValueError as e:
                raise FixtureError(f"{meta}: {e}") from None
            if not isinstance(spec, dict):
                raise FixtureError(f"{meta}: wants a JSON object")
        label, step_s = "", time.monotonic() - self.started
        if "sequence" in spec:
            spec, label, step_s = self._step(meta, spec)
        folder = (meta or body_file).parent

        if "json" in spec:
            data, suffix, note = json.dumps(spec["json"]).encode(), ".json", "inline json"
        else:
            name = spec.get("body")
            source = body_file if name is None else (folder / name if name else None)
            if source is not None:
                source = source.resolve()
                if root not in source.parents or not source.is_file():
                    raise FixtureError(f"{meta}: no body file {name!r} in its fixture folder")
                data, suffix, note = source.read_bytes(), source.suffix.lower(), \
                    f"{root.name}/{source.relative_to(root)}"
            else:
                data, suffix, note = b"", "", ""
        content_type = TYPES.get(suffix, "application/octet-stream")
        if suffix in TEXT:
            values = {"base": f"http://{host or base_default}",
                      "now_ms": str(int(time.time() * 1000)),
                      "step_ms": str(int(step_s * 1000))}
            data = PLACEHOLDER.sub(lambda m: values[m.group(1)], data.decode()).encode()

        status = int(spec.get("status", 200))
        headers = {"Content-Type": content_type} if data else {}
        headers.update({str(k): str(v) for k, v in spec.get("headers", {}).items()})
        if spec.get("chunked"):
            headers["Transfer-Encoding"] = "chunked"
        if label:
            note = f"{note} [{label}]".strip()
        return status, headers, data, note


class _Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # A plugin dropping an idle keep-alive socket (at the end of a run, or
        # when fetch resets after an error) isn't a fixture problem: stay quiet.
        if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class FixtureServer:
    """Fixtures served over HTTP on 127.0.0.1, in a background thread."""

    def __init__(self, roots: list[Path], port: int = DEFAULT_PORT, log=print):
        self.fixtures = Fixtures(roots)
        self.log = log
        handler = _make_handler(self)
        try:
            self.httpd = _Server(("127.0.0.1", port), handler)
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
            self.httpd = _Server(("127.0.0.1", 0), handler)  # any free port
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        # 127.0.0.1, not localhost: localhost may resolve to ::1 first, and the
        # server only listens on IPv4
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self) -> "FixtureServer":
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def reset(self) -> None:
        self.fixtures.reset()


def _make_handler(server: FixtureServer):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"     # keep-alive, as fetch asks for

        def log_message(self, *args):
            pass

        def _serve(self):
            length = int(self.headers.get("Content-Length") or 0)
            sent = self.rfile.read(length) if length else b""
            host = self.headers.get("Host")
            try:
                status, headers, body, note = server.fixtures.respond(
                    self.command, self.path, host, f"127.0.0.1:{server.port}")
            except FixtureError as e:
                status, headers, body, note = 500, {"Content-Type": "text/plain"}, \
                    f"{e}\n".encode(), f"fixture error: {e}"
            if status in (204, 304) or self.command == "HEAD":
                body = b""
                headers.pop("Transfer-Encoding", None)
            chunked = headers.get("Transfer-Encoding") == "chunked"
            self.send_response(status)
            for k, v in headers.items():
                self.send_header(k, v)
            if not chunked and status not in (204, 304):
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if chunked:
                # a few chunks, so a client's chunk parser actually gets exercised
                size = max(1, len(body) // 3 + 1)
                for i in range(0, len(body), size):
                    part = body[i:i + size]
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(part), part))
                self.wfile.write(b"0\r\n\r\n")
            else:
                self.wfile.write(body)
            what = f" ({len(sent)} B sent)" if sent else ""
            served = ", ".join(x for x in (note, f"{len(body)} B" if body else "no body") if x)
            server.log(f"fixtures: {self.command} {self.path}{what} -> {status} {served}")

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = _serve

    return Handler


def main() -> None:
    ap = argparse.ArgumentParser(description="Serve a fixture folder (see docs/FIXTURES.md).")
    ap.add_argument("folders", nargs="+", help="searched in order, first match wins")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = ap.parse_args()
    try:
        server = FixtureServer([Path(f) for f in args.folders], args.port,
                               log=lambda s: print(s, flush=True))
    except FixtureError as e:
        sys.exit(f"fixtures: {e}")
    print(f"fixtures: {', '.join(args.folders)} at {server.base}  (Ctrl-C to stop)", flush=True)
    try:
        server.httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
