# A scheduler instead of a slideshow

Stock firmware shows every switched-on plugin for a fixed turn
(`config.delay`), one after another. This replaces that with a scheduler:
plugins say how much they want the screen, and the one with the most to show
gets it. Plugins that say nothing keep taking turns as before, whenever no
plugin is asking.

No firmware build is involved. The plugin loop is `/main.py` on the device's
filesystem, a plain Python file (stock v1.0.0's is
`vendor/artmatrix/firmware/main.py`, byte for byte), so this is a small patch
to that file plus one module:

| File | What |
|---|---|
| `scheduler.py` | The rules, on the device as `/lib/scheduler.py`. The emulator's runner uses the same file, so `./amx run a b c` behaves like the patched device. |
| `main.patch` | The change to stock `main.py`: call the hooks, ask the scheduler instead of rotating on a timer. |
| `devroutes.py`, `wifi.py` | Push, log and reboot over Wi-Fi (below). |
| `deploy.sh` | Installs over USB. Backs up the stock file as `/main.stock.py` first; `--restore` puts it back. Refuses to touch a `/main.py` it doesn't recognise. |

## The hooks

All optional, and stock firmware ignores them, so a plugin using them still
runs everywhere.

- `background()`: called every frame while the plugin is off screen. Must
  not draw. Lets it keep polling, so it notices when it has news (stock
  firmware never calls an off-screen plugin).
- `ready()`: False when it has nothing to show (default True).
- `claim()`: how much it wants the screen now. The scale:

  | claim | meaning | example |
  |---|---|---|
  | 3 | event | a new song |
  | 2 | visit | a plane just came into view |
  | 1 | ongoing | music playing |
  | 0.5 | ambient | planes still in view after their visit |
  | 0 | nothing | |

A plugin with `claim()` is "hooked"; one without is "stock".

## The rules

Every frame, after the showing plugin draws:

1. The highest claim among ready hooked plugins wins. It takes over if it's
   higher than the showing plugin's, once that has been up 3 s (`DWELL_MS`),
   with the firmware's usual 500 ms fade.
2. When no hooked plugin claims more than 0, stock plugins take turns every
   `delay` seconds (the settings page's value), resuming where they left
   off. With no stock plugins switched on, the showing plugin stays.
3. A plugin that keeps failing still gets skipped, as stock.

## Install, update, undo

```bash
firmware/deploy.sh
firmware/deploy.sh --restore
```

From a project with this repo as its `emulator/` submodule:
`emulator/firmware/deploy.sh`. A broken `main.py` stops the panel and the
settings page but not USB, so `--restore` always works.

## Over Wi-Fi

The USB install also adds `devroutes.py` (on the device as
`/lib/devroutes.py`): a few routes on the settings web server to push
files, read the log and reboot, so the cable is only for the first install
and for recovery. `wifi.py` is the client:

```bash
export ARTMATRIX_HOST=mypanel.local
firmware/wifi.py push --reboot path/to/plugin /lib/plugins/plugin   # changed files only
firmware/wifi.py log -f                     # everything the panel prints
firmware/wifi.py reboot
firmware/deploy.sh --wifi mypanel.local     # update this firmware itself
```

- **Key.** Every route wants `Authorization: Bearer <key>`. The key is made
  on the first USB install, kept at `~/.config/artmatrix/devkey` (outside any
  repo; `$ARTMATRIX_KEY_FILE` to move it) and copied to the device as
  `/devkey`. Without it, or with the wrong one, the routes answer 404 like
  any unknown page. It's plain HTTP: the key keeps other devices on the
  network out, not someone watching its traffic.
- **Writes** go only to `/lib/...` and `/main.py`. A file is sent in 6 KB
  pieces beside the real one and renamed over it when the last piece lands,
  then checked by sha256, so a dropped push never leaves half a file.
- **The log** is the last 16 KB printed since boot, captured through an
  `os.dupterm` slot, so USB serial still gets everything too.
- WebREPL is in the firmware but no use here: its file transfer only runs
  while the REPL waits for input, so not while `main.py` runs the panel.

## Firmware updates

The official "firmware only" UF2 leaves the filesystem alone, so it keeps
this `main.py`, which may then not match the new firmware's native side.
The "with filesystem" UF2 resets everything to stock. Either way, after an
update: rebase `main.patch` onto the new `main.py`, update
`vendor/artmatrix`, and deploy again (`deploy.sh` refuses until the stock
file matches).
