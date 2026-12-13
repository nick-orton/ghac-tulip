# ghac-tulip

A MicroPython + LVGL 9 port of [ghac-droid](https://github.com/nick-orton/ghac-droid) / [ghac](https://github.com/nick-orton/ghac) (Great Home Audio Controller) for the **Tulip Creative Computer** (ESP32-S3, 1024×600 touchscreen).

Controls two backends directly over non-blocking TCP sockets:
- **MPD (Music Player Daemon)** — library browsing, play queue, playback transport, shuffle, live progress bar
- **SnapCast** — multi-room speaker volume sliders and mute toggles over JSON-RPC 2.0

## Features

- **Volume tab:** Per-room SnapCast volume sliders and mute buttons (themed unmuted/muted colors; offline speakers dimmed and disabled).
- **Queue tab:** View the MPD queue, tap any song to play, reorder (`Up`/`Down`), delete, or clear.
- **Library tab:** Browse MPD folders, enqueue individual tracks or entire folders, with checkmarks for tracks already in the queue.
- **Radio tab (read-only):** Lists internet radio stations stored as MPD `radio: <Name>` playlists (auto-refreshed via `stored_playlist` idle events); tap any station to tune in.
- **Settings tab:** Touch-editable MPD host/port, SnapCast host/port, Wi-Fi SSID/password with on-screen LVGL keyboard, live connection status, and all 7 dark themes from `ghac-droid` (`Turquoise`, `Nord`, `Gruvbox`, `Dracula`, `Solarized`, `Catppuccin`, `Monochrome`).
- **Persistent Now Playing bar:** Always visible at the bottom with title, artist/album, elapsed/total progress bar, Shuffle, Previous, Play/Pause, and Next controls.

## Deploying to Tulip

```sh
python3 tools/deploy.py --run
```

Or to launch manually from the Tulip REPL:

```python
tulip.run('ghac')
```

Settings are persisted on the Tulip at `/user/ghac_config.json`.

## Running Tests (macOS / Linux)

```sh
python3 -m unittest tests/test_protocols.py -v
```
