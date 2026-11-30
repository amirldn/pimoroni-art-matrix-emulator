# fetch_probe: drives the firmware's own fetch.AsyncFetch through the fixture
# server and checks every answer, as a plugin would see it. Not a real plugin:
# it's the emulator's end-to-end test of the fake-data seam (docs/FIXTURES.md).
#
#   ./amx render fixtures/fetch_probe --fixtures fixtures/example \
#       --config 'fetch_probe.api_base={{base}}' -n 300
#
# Prints one line per step and ends with "PROBE PASS" or "PROBE FAIL".
import os
from fetch import AsyncFetch, HTTPException
from plugin_config import plugin_config

COVER = "/lib/plugins/fetch_probe/cover.jpg"


def parse_url(url):
    """(host, port, use_tls, path) from http[s]://host[:port][/path]. A bare
    host means https, the real APIs' default."""
    scheme, _, rest = url.rpartition("://")
    tls = scheme != "http"
    hostport, _, path = rest.partition("/")
    host, _, port = hostport.partition(":")
    return host, int(port) if port else (443 if tls else 80), tls, "/" + path


cfg = plugin_config("fetch_probe", {"api_base": ""})
host, port, tls, _ = parse_url(cfg["api_base"] or "https://example.invalid")
api = AsyncFetch(host, port, use_tls=tls)
cover = None
state = {}   # what earlier steps learnt, for later ones


def check_track(f, name, cover_id):
    data = f.to_json()
    assert data["item"]["name"] == name, data["item"]["name"]
    assert data["item"]["cover"].endswith("/covers/" + cover_id), data["item"]["cover"]
    assert isinstance(data["progress_ms"], int)
    state["cover_url"] = data["item"]["cover"]
    return name


def check_token(f):
    token = f.to_json()["access_token"]
    api._headers["Authorization"] = "Bearer " + token   # as now_playing does
    return token


def check_retry_after(f):
    value = f.http_response_headers.get("Retry-After")
    assert value == "7", value
    return "Retry-After " + value


def check_unknown(f):
    assert bytes(f.body) == b'{"response": "unknown"}', bytes(f.body)
    return "unknown"


# (what, method, path, data, expected status, check of the response)
STEPS = [
    ("expired token", "GET", "/api/now", None, 401, None),
    ("refresh", "POST", "/api/token", "grant_type=refresh_token&refresh_token=example", 200, check_token),
    ("POST-only path, GET", "GET", "/api/token", None, 404, None),
    ("playing", "GET", "/api/now", None, 200, lambda f: check_track(f, "First light", "example-a")),
    ("cover", "COVER", None, None, 200, None),
    ("cover, in memory", "COVER_MEM", None, None, 200, None),
    ("still playing", "GET", "/api/now?additional_types=episode", None, 200,
     lambda f: check_track(f, "First light", "example-a")),
    ("track change", "GET", "/api/now", None, 200, lambda f: check_track(f, "Second wind", "example-b")),
    ("cover", "COVER", None, None, 200, None),
    ("nothing playing", "GET", "/api/now", None, 204, None),
    ("rate-limited", "GET", "/api/now", None, 429, check_retry_after),
    ("chunked", "GET", "/api/now", None, 200, lambda f: check_track(f, "Second wind", "example-b")),
    ("wildcard, known", "GET", "/api/lookup/KNOWN1", None, 200, lambda f: f.to_json()["response"]["name"]),
    ("wildcard, unknown", "GET", "/api/lookup/NOPE42", None, 404, check_unknown),
]
step = -1
current = None
failures = []


def start(i):
    global current, cover
    what, method, path, data, _, _ = STEPS[i]
    if method.startswith("COVER"):
        # the cover's host comes from the URL in the JSON, as a plugin would do it
        h, p, t, path = parse_url(state["cover_url"])
        current = AsyncFetch(h, p, use_tls=t)
        try:
            os.remove(COVER)
        except OSError:
            pass
        current.fetch(path, file=COVER if method == "COVER" else None)
    else:
        current = api
        current.fetch(path, data=data, method=method)


def finish(i, status, f):
    global cover
    what, method, path, _, want, check = STEPS[i]
    note = ""
    try:
        assert status == want, f"status {status}, wanted {want}"
        if method == "COVER":
            cover = image.load(COVER)
            note = f"{cover.width}x{cover.height} jpeg via file="
        elif method == "COVER_MEM":
            cover = image.load(bytes(f.body))
            note = f"{cover.width}x{cover.height} jpeg from .body"
        elif check:
            note = str(check(f))
        print(f"probe {i + 1:2}/{len(STEPS)} ok    {what}: {status} {note}")
    except Exception as e:  # noqa: BLE001 - a test reports every failure
        failures.append(what)
        print(f"probe {i + 1:2}/{len(STEPS)} FAIL  {what}: {e!r}")


def update():
    global step, current
    screen.pen = color.black
    screen.clear()
    if cover:
        screen.blit(cover, rect(0, 0, cover.width, cover.height), rect(0, 0, 128, 128))

    if step >= len(STEPS):
        return
    if current is None:
        step += 1
        if step == len(STEPS):
            print("PROBE PASS" if not failures else f"PROBE FAIL: {', '.join(failures)}")
            return
        start(step)
    try:
        status = current.update()
        if status == AsyncFetch.DONE:
            finish(step, current.http_status, current)
            current = None
    except HTTPException as e:
        finish(step, e.fetch.http_status, e.fetch)
        current = None
    except OSError as e:
        failures.append(STEPS[step][0])
        print(f"probe {step + 1:2}/{len(STEPS)} FAIL  {STEPS[step][0]}: network {e!r}")
        current = None
