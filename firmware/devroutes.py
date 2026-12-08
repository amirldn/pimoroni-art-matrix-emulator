# Developer routes for the settings web server: push files, read the log and
# reboot over Wi-Fi, so a USB cable is only needed to install this the first
# time (firmware/deploy.sh) or to recover. firmware/wifi.py is the client.
#
#   POST /dev/put      {"path", "offset", "data": base64, "last"}: a file in
#                      pieces, written beside the real one (path + ".part")
#                      and renamed over it when the last piece lands, so an
#                      interrupted push never leaves half a file
#   POST /dev/sums     {"paths": [...]}: each file's sha256, or null
#   POST /dev/rm       {"path"}
#   GET  /dev/log      the last LOG_BYTES of everything printed since boot
#   POST /dev/reboot
#
# Every route needs "Authorization: Bearer <key>", the key being the contents
# of /devkey on the device (written over USB by deploy.sh). Without a key
# file, or with the wrong key, the routes answer 404 like any unknown page.
# Plain HTTP: the key keeps out other devices on the network, it doesn't
# stand up to someone watching that network's traffic.
#
# Writes are limited to /lib and /main.py, which is all a deploy touches.
import binascii
import hashlib
import io
import json
import os

import machine
from phew import server

KEY_FILE = "/devkey"
LOG_BYTES = 16 * 1024
NOT_FOUND = ("404 Not Found Buddy!", 404)


# --- the log: everything printed, via a dupterm slot ------------------------

class _Tail(io.IOBase):
    def __init__(self):
        self.buf = bytearray()

    def write(self, b):
        self.buf.extend(b)
        if len(self.buf) > 2 * LOG_BYTES:            # trim now and then, not every write
            self.buf = self.buf[-LOG_BYTES:]
        return len(b)

    def readinto(self, _b):
        return None                                  # never any input

    def ioctl(self, _op, _arg):
        return 0                                     # never readable


TAIL = _Tail()
try:
    _prev = os.dupterm(TAIL)
    if _prev is not None:                            # the slot was taken: give it back
        os.dupterm(_prev)
        TAIL = None
except (AttributeError, OSError):
    TAIL = None


# --- the key ----------------------------------------------------------------

_key = None


def _authorised(request):
    global _key
    if _key is None:
        try:
            with open(KEY_FILE) as f:
                _key = f.read().strip()
        except OSError:
            return False
    if len(_key) < 16:
        return False
    given = request.headers.get("authorization", "")
    want = "Bearer " + _key
    if len(given) != len(want):
        return False
    diff = 0
    for a, b in zip(given, want):                    # same time however much matches
        diff |= ord(a) ^ ord(b)
    return diff == 0


def _allowed(path):
    return (isinstance(path, str) and ".." not in path and "//" not in path
            and (path == "/main.py" or (path.startswith("/lib/") and len(path) > 5)))


def _exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def _makedirs(path):
    d = ""
    for part in path.split("/")[1:-1]:
        d += "/" + part
        if not _exists(d):
            os.mkdir(d)


def _sha256(path):
    h = hashlib.sha256()
    buf = bytearray(1024)
    with open(path, "rb") as f:
        while True:
            n = f.readinto(buf)
            if not n:
                break
            h.update(memoryview(buf)[:n])
    return binascii.hexlify(h.digest()).decode()


def _json(obj, status=200):
    return json.dumps(obj), status, "application/json"


# --- the routes ---------------------------------------------------------------

@server.route("/dev/put", methods=["POST"])
def dev_put(request):
    if not _authorised(request):
        return NOT_FOUND
    d = request.data
    path = d.get("path")
    if not _allowed(path):
        return _json({"error": "path not allowed"}, 400)
    offset = int(d.get("offset", 0))
    data = binascii.a2b_base64(d.get("data", ""))
    part = path + ".part"
    if offset == 0:
        _makedirs(path)
        mode = "wb"
    else:
        have = os.stat(part)[6] if _exists(part) else -1
        if have != offset:                           # a piece went missing: start over
            return _json({"error": "expected offset {}".format(have)}, 409)
        mode = "ab"
    with open(part, mode) as f:
        f.write(data)
    size = offset + len(data)
    if not d.get("last"):
        return _json({"size": size})
    if _exists(path):
        os.remove(path)
    os.rename(part, path)
    print("dev: wrote {} ({} bytes)".format(path, size))
    return _json({"size": size, "sha256": _sha256(path)})


@server.route("/dev/sums", methods=["POST"])
def dev_sums(request):
    """{"paths": [...]} -> {path: sha256 or null}, so a push skips what's there."""
    if not _authorised(request):
        return NOT_FOUND
    out = {}
    for path in request.data.get("paths", []):
        out[path] = _sha256(path) if _allowed(path) and _exists(path) else None
    return _json(out)


@server.route("/dev/rm", methods=["POST"])
def dev_rm(request):
    if not _authorised(request):
        return NOT_FOUND
    path = request.data.get("path")
    if not _allowed(path):
        return _json({"error": "path not allowed"}, 400)
    if _exists(path):
        os.remove(path)
        print("dev: removed " + path)
        return _json({"removed": True})
    return _json({"removed": False})


@server.route("/dev/log", methods=["GET"])
def dev_log(request):
    if not _authorised(request):
        return NOT_FOUND
    if TAIL is None:
        return "no log: dupterm unavailable\n", 200, "text/plain"
    return bytes(TAIL.buf[-LOG_BYTES:]), 200, "text/plain"


@server.route("/dev/reboot", methods=["POST"])
def dev_reboot(request):
    if not _authorised(request):
        return NOT_FOUND
    print("dev: rebooting")
    # after the response has gone out, or the client waits on a dead socket
    machine.Timer(mode=machine.Timer.ONE_SHOT, period=500, callback=lambda _t: machine.reset())
    return _json({"rebooting": True})
