#!/usr/bin/env python3
"""Deploy ghac-tulip files to a Tulip Creative Computer over USB serial.

Uses only the Python standard library (no pyserial/mpremote required).
"""

import argparse
import base64
import glob
import json
import os
import select
import sys
import termios
import time

try:
    import tomllib
except ImportError:
    tomllib = None

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES_TO_DEPLOY = [
    ("ghac.py", "/user/ghac.py"),
    ("ghac_tulip/__init__.py", "/user/ghac_tulip/__init__.py"),
    ("ghac_tulip/themes.py", "/user/ghac_tulip/themes.py"),
    ("ghac_tulip/config.py", "/user/ghac_tulip/config.py"),
    ("ghac_tulip/mpd_protocol.py", "/user/ghac_tulip/mpd_protocol.py"),
    ("ghac_tulip/mpd_client.py", "/user/ghac_tulip/mpd_client.py"),
    ("ghac_tulip/snapcast_client.py", "/user/ghac_tulip/snapcast_client.py"),
    ("ghac_tulip/ui.py", "/user/ghac_tulip/ui.py"),
]


def find_port():
    matches = sorted(glob.glob("/dev/cu.wchusbserial*") + glob.glob("/dev/cu.usbserial*"))
    return matches[0] if matches else None


def open_serial(port):
    fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CLOCAL | termios.CREAD
    attrs[3] = 0
    attrs[4] = termios.B115200
    attrs[5] = termios.B115200
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    return fd


def read_all(fd, timeout=1.0, idle=0.2):
    buf = bytearray()
    start = time.time()
    last = start
    while True:
        now = time.time()
        if now - start > timeout:
            break
        if buf and (now - last > idle):
            break
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            try:
                chunk = os.read(fd, 4096)
                if chunk:
                    buf.extend(chunk)
                    last = time.time()
            except BlockingIOError:
                pass
    return bytes(buf)


def write_chunked(fd, data, chunk_size=64, delay=0.015):
    mv = memoryview(data)
    pos = 0
    while pos < len(data):
        try:
            n = os.write(fd, mv[pos:pos + chunk_size])
            pos += n
        except BlockingIOError:
            time.sleep(0.01)
            continue
        time.sleep(delay)


def exec_raw(fd, code, timeout=10.0):
    write_chunked(fd, code.encode("utf-8") + b"\x04")
    buf = bytearray()
    start = time.time()
    while time.time() - start < timeout:
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            try:
                chunk = os.read(fd, 4096)
                if chunk:
                    buf.extend(chunk)
                    if buf.count(b"\x04") >= 2:
                        break
            except BlockingIOError:
                pass
    parts = bytes(buf).split(b"\x04")
    out = parts[0][2:] if parts and parts[0].startswith(b"OK") else (parts[0] if parts else b"")
    err = parts[1] if len(parts) > 1 else b""
    if err:
        raise RuntimeError("MicroPython error:\n" + err.decode("utf-8", errors="replace"))
    return out.decode("utf-8", errors="replace")


def upload_file(fd, local_path, remote_path):
    with open(local_path, "rb") as f:
        data = f.read()
    exec_raw(fd, "f = open(%r, 'wb'); f.close()" % remote_path)
    # Write in 384-byte binary chunks (512 bytes base64) so UART RX never overflows
    step = 384
    for i in range(0, len(data), step):
        b64 = base64.b64encode(data[i:i + step]).decode("ascii")
        exec_raw(
            fd,
            "import ubinascii\nf = open(%r, 'ab')\nf.write(ubinascii.a2b_base64(%r))\nf.close()"
            % (remote_path, b64),
        )
    print("  Uploaded %s -> %s (%d bytes)" % (os.path.relpath(local_path, REPO_ROOT), remote_path, len(data)))


def parse_ghacrc(path):
    """Parse ~/.config/.ghacrc (TOML) for [mpd] and [snapserver] ip/port."""
    with open(path, "rb") as f:
        raw = f.read()
    if tomllib is not None:
        data = tomllib.loads(raw.decode("utf-8"))
        mpd = data.get("mpd", {})
        snap = data.get("snapserver", {})
        return {
            "mpd_host": str(mpd.get("ip", "")),
            "mpd_port": int(mpd.get("port", 6600)),
            "snapcast_host": str(snap.get("ip", "")),
            "snapcast_port": int(snap.get("port", 1705)),
        }
    # Minimal fallback parser for Python < 3.11
    section = None
    out = {"mpd_host": "", "mpd_port": 6600, "snapcast_host": "", "snapcast_port": 1705}
    for line in raw.decode("utf-8").splitlines():
        s = line.split("#", 1)[0].strip()
        if not s:
            continue
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip()
        elif "=" in s and section in ("mpd", "snapserver"):
            k, v = [p.strip() for p in s.split("=", 1)]
            v = v.strip('"').strip("'")
            if section == "mpd" and k == "ip":
                out["mpd_host"] = v
            elif section == "mpd" and k == "port":
                out["mpd_port"] = int(v)
            elif section == "snapserver" and k == "ip":
                out["snapcast_host"] = v
            elif section == "snapserver" and k == "port":
                out["snapcast_port"] = int(v)
    return out


def main():
    parser = argparse.ArgumentParser(description="Deploy ghac-tulip to Tulip Creative Computer")
    parser.add_argument("--port", default=None, help="Serial port (auto-detected if omitted)")
    parser.add_argument("--run", action="store_true", help="Launch tulip.run('ghac') after deploy")
    parser.add_argument("--sync-ghacrc", nargs="?", const="~/.config/.ghacrc", default=None,
                        help="Sync MPD & SnapCast server settings from ~/.config/.ghacrc to /user/ghac_config.json")
    parser.add_argument("--no-upload", action="store_true", help="Skip uploading Python source files")
    parser.add_argument("files", nargs="*", help="Optional subset of relative file paths to upload")
    args = parser.parse_args()

    port = args.port or find_port()
    if not port:
        print("Error: no /dev/cu.wchusbserial* or /dev/cu.usbserial* device found.", file=sys.stderr)
        sys.exit(1)

    print("Connecting to Tulip on %s..." % port)
    fd = open_serial(port)
    try:
        read_all(fd, timeout=0.5, idle=0.1)
        os.write(fd, b"\r\n")
        probe = read_all(fd, timeout=1.0, idle=0.2)
        if b">>>" not in probe:
            # Try Ctrl-C once to get back to REPL prompt if needed
            os.write(fd, b"\x03\r\n")
            probe = read_all(fd, timeout=1.5, idle=0.3)
        if b">>>" not in probe:
            print("Error: did not receive MicroPython REPL prompt. Got:", repr(probe), file=sys.stderr)
            sys.exit(1)

        # Enter Raw REPL
        os.write(fd, b"\x01")
        ack = read_all(fd, timeout=1.5, idle=0.2)
        if b"raw REPL" not in ack:
            print("Error: failed to enter raw REPL:", repr(ack), file=sys.stderr)
            sys.exit(1)

        # Ensure /user/ghac_tulip exists
        exec_raw(fd, "import os\ntry:\n os.mkdir('/user/ghac_tulip')\nexcept OSError:\n pass")

        if not args.no_upload:
            targets = FILES_TO_DEPLOY
            if args.files:
                wanted = set(args.files)
                targets = [(l, r) for (l, r) in FILES_TO_DEPLOY if l in wanted]
            for rel_local, remote_path in targets:
                upload_file(fd, os.path.join(REPO_ROOT, rel_local), remote_path)

        if args.sync_ghacrc:
            rc_path = os.path.expanduser(args.sync_ghacrc)
            rc_cfg = parse_ghacrc(rc_path)
            print("Syncing %s -> /user/ghac_config.json (%s)..." % (rc_path, rc_cfg))
            exec_raw(
                fd,
                "import sys\n"
                "if '/user' not in sys.path: sys.path.append('/user')\n"
                "from ghac_tulip import config\n"
                "c = config.load_config()\n"
                "c.update(%r)\n"
                "config.save_config(c)\n"
                "print('SAVED:', c['mpd_host'], c['mpd_port'], c['snapcast_host'], c['snapcast_port'])\n"
                % rc_cfg,
            )

        if args.run:
            print("Launching tulip.run('ghac')...")
            # Close previous ghac app cleanly if running, then reload and run
            out = exec_raw(
                fd,
                "import sys, tulip\n"
                "if 'ghac' in tulip.running_apps:\n"
                " tulip.running_apps['ghac'].quit()\n"
                "for k in list(sys.modules.keys()):\n"
                " if k == 'ghac' or k.startswith('ghac_tulip'):\n"
                "  del sys.modules[k]\n"
                "tulip.run('ghac')\n"
                "print('WIFI_IP:', tulip.ip())\n",
                timeout=10.0,
            )
            if out.strip():
                print(out.strip())

        # Exit Raw REPL back to normal REPL
        os.write(fd, b"\x02")
        read_all(fd, timeout=0.5, idle=0.1)
        print("Done!")
    finally:
        os.close(fd)


if __name__ == "__main__":
    main()
