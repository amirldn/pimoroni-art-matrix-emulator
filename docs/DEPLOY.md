# Getting a plugin onto the Art Matrix

The device only installs over Wi-Fi from Pimoroni's own plugin index
(`docs/PLATFORM.md`, *Installing plugins*), so your own plugins go on over USB.

## Out of the box

1. Plug the **programming** USB-C port into the Mac. The board has a separate
   USB-C port that only powers the panel.
2. Run:

   ```bash
   scripts/deploy.sh plugins/<name>
   ```

   It checks the plugin (folder name, `package.json`, that every `.py`
   compiles under the same MicroPython as the emulator), copies it to
   `/lib/plugins/<name>/` in one `mpremote` session, and resets the board
   (a full reset: `mpremote soft-reset` would leave it stopped at the REPL).
   `--dry-run` shows the commands without touching the device; `--port` picks
   the serial port when there's more than one; `--no-reset` skips the reset.
3. Open `http://<name>.local` (the name you gave the frame during setup) and
   switch the plugin on. Its settings page is its `config.html`.

The device's `config.json` is never overwritten, so settings saved from the
web page survive a redeploy. Thonny works too (`vendor/artmatrix/docs/plugins.md:33-38`),
but close it before using `mpremote`: only one program can hold the port.

Useful by hand:

```bash
mpremote ls :/lib/plugins
```

```bash
mpremote repl
```

The REPL shows the running firmware's output, including a plugin's
`print()`s and tracebacks.

## Secrets

Keep credentials out of plugin source. The official `now_playing` plugin
shows the pattern: a PKCE login run by its `config.html` in your browser,
needing only a client ID, with the tokens saved on the device. Anything else a
plugin needs goes in through its settings page. `deploy.sh` skips `.env`,
`secrets*` and `config.json`.

## Over Wi-Fi

`firmware/` replaces the stock slideshow with a scheduler, and its USB
install also adds routes for pushing files, reading the log and rebooting
over Wi-Fi, with a key (`firmware/README.md`, *Over Wi-Fi*). After that
first install, plugins go on without the cable:

```bash
firmware/wifi.py --host <name>.local push --reboot plugins/<name> /lib/plugins/<name>
```

## Thin plugins, optional server

A pattern worth considering: plugins that work on their own, but can take a
server URL in their settings and fetch a small JSON document from it with
`AsyncFetch`, so behaviour can change without a redeploy. If the server is
missing or failing, fall back to built-in behaviour, never a blank panel.
