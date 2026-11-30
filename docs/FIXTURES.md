# Fixtures: fake API data for plugins

Plugins that fetch from web APIs can run against canned responses instead of
the real services, so every state (playing, paused, token expired,
rate-limited, empty, malformed) can be shown on demand and checked headless.

```bash
./amx run mine --fixtures fixtures/example --config 'mine.api_base={{base}}'
./amx render mine --fixtures fixtures/example --config 'mine.api_base={{base}}' -n 600
```

`--fixtures DIR` starts a small HTTP server (`emulator/host/fixtures.py`,
standard library only) for the length of the run. It listens on
`127.0.0.1:8129` (`--fixtures-port` to change it; if the port is busy it takes
any free one and says so) and serves files from `DIR` by request path and
method. Every request is logged as one line in the run's output, beside the
plugin's own prints:

```
amx: fixtures from fixtures/example at http://127.0.0.1:8129
fixtures: GET /api/now -> 401 inline json [1/6], 54 B
fixtures: POST /api/token (46 B sent) -> 200 example/api/token.POST.json, 81 B
fixtures: GET /api/now -> 200 example/api/now.first.json [2/6], 219 B
fixtures: GET /covers/example-a -> 200 example/covers/example-a.jpg, 2392 B
fixtures: GET /api/now -> 204 [4/6], no body
```

`--fixtures` can be given more than once. The folders are searched in order and
the first match wins, so a scenario can be layered over shared files (covers,
a token endpoint) or a music scenario run beside a flights one.

To poke at a folder without a run: `python3 emulator/host/fixtures.py DIR...`
and `curl http://127.0.0.1:8129/...`.

## How a plugin reaches it

Plugins use `fetch.AsyncFetch(host, port, use_tls)`, so the server only needs
the plugin to point its requests somewhere else. The convention:

- A plugin that fetches from the web takes one string setting, **`api_base`**.
  Blank (the default) means the real services. Set, it's a base URL such as
  `http://127.0.0.1:8129`, and *every* request the plugin makes goes there
  instead, whatever service it was for: one server stands in for all of them,
  since their paths don't collide.
- `http://` means plain HTTP and port 80 unless given; `https://` or a bare
  host means TLS and 443. One URL rather than a host plus a `use_tls`
  checkbox: `plugin_config` reads booleans as "the key is present", so
  `use_tls=false` would read as true.
- In `--config`, `{{base}}` stands for the server's address (whatever port it
  ended up on). Quote it for the shell.
- URLs that arrive inside responses (a cover image, a next page) are followed
  as given: write them as `{{base}}/...` in fixture files (below), and have
  the plugin take host, port and scheme from the URL rather than hard-coding
  the CDN's host.

```python
def parse_url(url):
    """(host, port, use_tls, path) from http[s]://host[:port][/path]."""
    scheme, _, rest = url.rpartition("://")
    tls = scheme != "http"
    hostport, _, path = rest.partition("/")
    host, _, port = hostport.partition(":")
    return host, int(port) if port else (443 if tls else 80), tls, "/" + path
```

Nothing else changes: the plugin's code path, `fetch.py`, the status handling
and the exceptions are the ones it will meet on the device.

## Folder layout

The request path maps onto folders; the last segment names files.

| Request | Served from |
|---|---|
| `GET /v1/items/latest` | `v1/items/latest.json` (any extension: `.json`, `.jpg`, `.png`, `.txt`, ...) |
| `POST /oauth/token` | `oauth/token.POST.json`, else `oauth/token.json` |
| `GET /img/ab12cd` | `img/ab12cd.jpg` (the extension sets `Content-Type`; URLs needn't have one) |
| `GET /geo/lat/12.3/lon/-45.6` | `geo/lat/_/lon/_.json`: a folder or file named `_` matches any one segment |
| `GET /lookup/XYZ` with no `lookup/XYZ.*` | `lookup/_.json` or `lookup/_.meta.json`: the wildcard is the fallback |

- Exact names beat `_`; a method-specific file (`NAME.POST.json`) beats a plain
  one. A path with only a `NAME.POST.*` answers other methods with a 404.
- **Query strings are ignored** for matching (they still appear in the log), so
  `?market=GB&additional_types=episode` needn't be mirrored in file names.
- Anything unmatched gets a 404 `no fixture`, logged.
- Files named `NAME.something.ext`, where `something` isn't a method, aren't
  routes: use them for sequence bodies kept beside the route, e.g.
  `now.track-b.json`.

### Placeholders

Text bodies (`.json`, `.txt`, `.html`) have these replaced as they're served:

| | |
|---|---|
| `{{base}}` | `http://` + the request's `Host`, e.g. `http://127.0.0.1:8129` |
| `{{now_ms}}` | Unix time in ms (timestamps) |
| `{{step_ms}}` | ms since this sequence step began (or since the run started): a progress value that advances, e.g. `"progress_ms": {{step_ms}}` |

## Sidecars: status, headers, inline bodies

`NAME.meta.json` (or `NAME.POST.meta.json`) sits beside a route and says how to
answer. All keys are optional; a sidecar can stand alone with no body file.

```json
{"status": 429, "headers": {"Retry-After": "7"}, "json": {"error": "slow down"}}
```

| Key | Meaning |
|---|---|
| `status` | HTTP status, default 200. 204 and 304 never carry a body |
| `headers` | extra response headers |
| `body` | file to send, relative to the sidecar's folder. Default: the route's own body file, if any. `""` for none |
| `json` | an inline JSON body instead of a file |
| `chunked` | `true` sends the body with `Transfer-Encoding: chunked`, in a few chunks |

## Sequences

A sidecar with `sequence` answers each request with the current step, so state
can change across polls: a 401 then a 200 after a token refresh, or a track
that changes every few polls.

```json
{
  "loop": true,
  "sequence": [
    {"status": 401, "json": {"error": "token expired"}, "times": 1},
    {"body": "now.track-a.json", "times": 4},
    {"body": "now.track-b.json", "seconds": 30}
  ]
}
```

- Each step takes the sidecar keys above, plus how long it lasts: `times`
  (requests) or `seconds` (wall clock, from the step's first request). A step
  with neither lasts for ever.
- After the last step: with `"loop": true` back to the first, otherwise the
  last step repeats.
- Prefer `times`: it's deterministic under `render`, whose virtual clock runs
  faster than the wall clock the server sees.
- Each sequence starts over when the run (re)starts, including amx's reload
  on a plugin edit. Fixture files are read on every request, so edits to them
  apply at once.

## Example and self-test

`fixtures/example/` is a small generic scenario and `fixtures/fetch_probe/` a
plugin that drives the firmware's real `fetch.AsyncFetch` through it and checks
each answer: a 401, a POST token refresh, a GET refused on a POST-only path,
200 JSON, a JPEG downloaded with `file=` then `image.load`, the same JPEG from
`.body`, a track change, 204, 429 with `Retry-After`, a chunked 200, and a
wildcard hit and miss.

```bash
./amx render fixtures/fetch_probe --fixtures fixtures/example \
    --config 'fetch_probe.api_base={{base}}' -n 300
```

It prints one line per step and ends with `PROBE PASS` or `PROBE FAIL: ...`.
`./amx check fixtures/fetch_probe` runs the same thing from
`fixtures/fetch_probe/checks.json` and fails unless it prints `PROBE PASS`
([EMULATOR.md](EMULATOR.md), *Checks*).
