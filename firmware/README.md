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

## Firmware updates

The official "firmware only" UF2 leaves the filesystem alone, so it keeps
this `main.py`, which may then not match the new firmware's native side.
The "with filesystem" UF2 resets everything to stock. Either way, after an
update: rebase `main.patch` onto the new `main.py`, update
`vendor/artmatrix`, and deploy again (`deploy.sh` refuses until the stock
file matches).
