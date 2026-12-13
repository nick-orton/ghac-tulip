# Tulip Creative Computer — Device Notes

Inspected on **2026-12-13** over USB serial from macOS.

## USB & Serial Connection (macOS)

- **Serial Device:** `/dev/cu.wchusbserial11310` (115200 baud, 8N1, no flow control)
- **USB Bridge Chip:** WCH / QinHeng CH340 variant
  - **Vendor ID:** `0x1a86` (`6790`)
  - **Product ID:** `0x7522` (`29986`)
  - **Device Class:** `0xff` (vendor-specific)
- **Driver Requirement:** macOS's built-in CH340 driver only binds to PID `0x7523` and ignores `0x7522`. Requires WCH's official DriverKit driver (`CH34xVCPDriver` from `WCHSoftGroup/ch34xser_macos`), enabled in **System Settings → Privacy & Security** (or **General → Login Items & Extensions → Driver Extensions**).

## Hardware & Board

- **Board:** `TULIP4_R11` (`TulipCC with ESP32S3`)
- **CPU:** ESP32-S3 @ **240 MHz**
  - Core 0: Display & touchscreen
  - Core 1: USB Host (`usb_host_install`)
- **Flash:** **32 MB** Octal SPI (`33,554,432` bytes)
- **RAM (MicroPython Heap):** ~**3.36 MB** (`3,321,392` bytes free / `38,416` bytes allocated at idle)
- **Display:** **1024 × 600**, ~**33.9 FPS**, brightness `9`
- **Touchscreen:** I2C at **`0x5D`** (Goodix GT911)
- **Battery (at inspection):** `3.87 V`

## Firmware & Runtime

- **Tulip Version:** `20260117-82e69df33`
- **MicroPython:** `v1.24.0-preview.409.g82e69df33.dirty` (built `2026-01-17`, `_mpy=11014`)
- **Default App:** `repl`
- **Wi-Fi:** Off / disconnected by default (`/user/boot.py` has a commented-out `tulip.wifi(...)` call)

## Filesystem

| Mount | Total | Free (at inspection) | Contents |
|---|---:|---:|---|
| `/user` | `21,569,536` B (~20.6 MB) | `21,544,960` B (~20.5 MB) | `boot.py`, `lib/` (empty) |
| `/sys` | `3,145,728` B (3.0 MB) | `1,196,032` B (~1.14 MB) | `ex/`, `im/` |

### Built-in Examples (`/sys/ex`)
- Scripts & apps: `ansi.py`, `bunny_bounce`, `buttons.py`, `calibrate.py`, `fonts.py`, `g`, `joy.py`, `my_drums.py`, `my_juno6.py`, `my_voices.py`, `my_worldui.py`, `parallax.py`, `planet_boing`, `rgb332.py`, `screensaver.py`, `wordpad.py`, `xanadu.py`
- Assets: `bcla3.wav`, `vlng3.wav`, `vlsa3.wav`, `woodpiano.txt`
- Images (`/sys/im`): `tiny_town`

## Key Built-in Modules

- **`tulip`**:
  - System / device: `version()`, `board()`, `build_strings()`, `screen_size()`, `fps()`, `brightness()`, `battery()`, `free_disk_bytes()`, `ip()`, `wifi()`, `upgrade()`, `screenshot()`
  - Graphics & display: `bg_*` (`bg_pixel`, `bg_line`, `bg_rect`, `bg_circle`, `bg_blit`, `bg_png`, `bg_scroll`, `bg_swap`, etc.), `sprite_*` (`sprite_register`, `sprite_move`, `sprite_on`/`off`, `sprite_png`), `tfb_*` (text framebuffer), `Colors`, `rgb`, `rgb332_565`
  - UI (LVGL): `UIScreen`, `UIElement`, `UIButton`, `UICheckbox`, `UILabel`, `UISlider`, `UIText`, `TabView`, `TextEntry`, `lv`, `launcher`
  - Input & MIDI: `touch()`, `touch_callback()`, `touch_delta()`, `key*`, `keyboard*`, `Joy`, `midi_in`, `midi_out`, `midi_callback`, `seq_*`
- **`amy`**:
  - Built-in AMY synthesizer engine (`send`, `write`, `reset`, `play`, `reverb`, `chorus`, `echo`, `load_sample`, `disk_sample`, `inject_midi`, `sysex_write`, FM/additive/subtractive/PCM/Karplus-Strong voices, filters, envelopes, sequencer)

## Quirks & Gotchas

- **Avoid calling `tulip.cpu()`** on firmware `20260117-82e69df33`: it triggers a `LoadProhibited` (NULL pointer dereference, `EXCVADDR: 0x00000000`) panic on Core 1 and reboots the board.
- **Chunk serial writes in Raw REPL:** sending large scripts in a single write over `/dev/cu.wchusbserial11310` can overflow the UART RX buffer; chunk writes (e.g., 64 bytes with a ~20 ms pause) for reliable Raw REPL execution.
- **Use `tulip.frame_callback()` instead of `lv.timer_create()`:** creating LVGL timers from Python stalls LVGL's Core 0 input/render loop on Tulip; schedule periodic Python work via `tulip.frame_callback()` in `screen.activate_callback` (and clear it in `deactivate_callback` / `quit_callback`).
- **LVGL 9 bindings:** flags live on `lv.obj.FLAG` (not `lv.OBJ_FLAG`), and `lv.keyboard` defaults to `lv.ALIGN.BOTTOM_MID` (use `kb.align(lv.ALIGN.BOTTOM_MID, 0, 0)` rather than `set_pos`).
- **MicroPython `bytearray`:** does not support slice deletion (`del buf[:n]`); reassign with `buf = buf[n:]`.
