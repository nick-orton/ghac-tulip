"""Non-blocking SnapCast JSON-RPC 2.0 client over TCP."""

import errno
import json
import select
import socket
import time

INPROGRESS_ERRNOS = (getattr(errno, "EINPROGRESS", 115), 115, 36)
WOULDBLOCK_ERRNOS = (getattr(errno, "EAGAIN", 11), getattr(errno, "EWOULDBLOCK", 11), 11, 35)


def _now_ms():
    if hasattr(time, "ticks_ms"):
        return time.ticks_ms()
    return int(time.monotonic() * 1000)


def _diff_ms(a, b):
    if hasattr(time, "ticks_diff"):
        return time.ticks_diff(a, b)
    return a - b


def parse_server_status(result):
    """Flatten SnapCast Server.GetStatus result into a list of speaker dicts."""
    clients = []
    if not isinstance(result, dict):
        return clients
    server = result.get("server") or {}
    groups = server.get("groups") or []
    for group in groups:
        for node in (group.get("clients") or []):
            cfg = node.get("config") or {}
            vol = cfg.get("volume") or {}
            host = node.get("host") or {}
            name = (cfg.get("name") or "").strip()
            if not name:
                name = (host.get("name") or "").strip() or node.get("id", "Speaker")
            clients.append({
                "id": node.get("id", ""),
                "name": name,
                "volume": int(vol.get("percent", 0)),
                "muted": bool(vol.get("muted", False)),
                "connected": bool(node.get("connected", False)),
            })
    return clients


class SnapcastClient:
    """Non-blocking SnapCast TCP JSON-RPC client with reconnect and state cache."""

    def __init__(self, on_change=None):
        self.host = ""
        self.port = 1705
        self.on_change = on_change

        self.sock = None
        self.connection_state = "disconnected"  # disconnected | connecting | connected
        self.status_message = "Not configured"
        self.last_error = ""

        self._rx_buf = bytearray()
        self._tx_buf = bytearray()
        self._next_id = 1
        self._pending = {}  # id -> callback(result, error)

        self._backoff_ms = 1000
        self._next_reconnect_ms = 0
        self._connect_started_ms = 0
        self._status_pending = False

        self.clients = []  # list of speaker dicts

    def configure(self, host, port=1705):
        host = (host or "").strip()
        port = int(port) if port else 1705
        self.close()
        self.host = host
        self.port = port
        self._backoff_ms = 1000
        self._next_reconnect_ms = 0
        if not host:
            self.connection_state = "disconnected"
            self.status_message = "Not configured"
            self._notify("connection")
            return
        self._start_connect()

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
        self._rx_buf = bytearray()
        self._tx_buf = bytearray()
        self._pending = {}
        self._status_pending = False
        self.connection_state = "disconnected"

    def _notify(self, kind):
        if self.on_change:
            try:
                self.on_change(kind)
            except Exception:
                pass

    def _start_connect(self):
        if not self.host:
            return
        self.close()
        self.connection_state = "connecting"
        self.status_message = "Connecting to %s:%d..." % (self.host, self.port)
        self._connect_started_ms = _now_ms()
        try:
            infos = socket.getaddrinfo(self.host, self.port, socket.AF_INET, socket.SOCK_STREAM)
            addr = infos[0][-1]
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            try:
                s.connect(addr)
                self.sock = s
                self._on_connected()
                return
            except OSError as e:
                code = e.args[0] if e.args else 0
                if code in INPROGRESS_ERRNOS:
                    self.sock = s
                    self._notify("connection")
                    return
                s.close()
                self._handle_disconnect(str(e))
        except Exception as e:
            self._handle_disconnect(str(e))

    def _on_connected(self):
        self.connection_state = "connected"
        self.status_message = "Connected"
        self.last_error = ""
        self._backoff_ms = 1000
        self._notify("connection")
        self.refresh_status()

    def _handle_disconnect(self, reason):
        self.close()
        self.last_error = reason
        self.connection_state = "disconnected"
        self.status_message = "Disconnected: %s" % reason if reason else "Disconnected"
        self._next_reconnect_ms = _now_ms() + self._backoff_ms
        self._backoff_ms = min(self._backoff_ms * 2, 15000)
        self._notify("connection")

    def _flush_tx(self):
        if not self._tx_buf or self.sock is None:
            return True
        try:
            n = self.sock.send(self._tx_buf)
            if n and n > 0:
                self._tx_buf = self._tx_buf[n:]
            return True
        except OSError as e:
            code = e.args[0] if e.args else 0
            if code in WOULDBLOCK_ERRNOS:
                return True
            self._handle_disconnect(str(e))
            return False

    def call(self, method, params=None, callback=None):
        if self.connection_state != "connected" or self.sock is None:
            return False
        req_id = self._next_id
        self._next_id += 1
        req = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
        }
        if params is not None:
            req["params"] = params
        if callback is not None:
            self._pending[req_id] = callback
        line = json.dumps(req) + "\n"
        self._tx_buf.extend(line.encode("utf-8"))
        self._flush_tx()
        return True

    def poll(self):
        if not self.host:
            return

        now = _now_ms()
        if self.connection_state == "disconnected":
            if _diff_ms(now, self._next_reconnect_ms) >= 0:
                self._start_connect()
            return

        if self.sock is None:
            return

        if self.connection_state == "connecting":
            if _diff_ms(now, self._connect_started_ms) > 5000:
                self._handle_disconnect("Connection timed out")
                return
            try:
                _, w, x = select.select([], [self.sock], [self.sock], 0)
            except Exception as e:
                self._handle_disconnect(str(e))
                return
            if x:
                self._handle_disconnect("Connection failed")
                return
            if w:
                try:
                    err = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                except Exception:
                    err = 0
                if err != 0:
                    self._handle_disconnect("Socket error %d" % err)
                    return
                self._on_connected()
            return

        if self._tx_buf:
            if not self._flush_tx():
                return

        try:
            r, _, x = select.select([self.sock], [], [self.sock], 0)
        except Exception as e:
            self._handle_disconnect(str(e))
            return

        if x:
            self._handle_disconnect("Socket error")
            return

        if r:
            while True:
                try:
                    chunk = self.sock.recv(2048)
                except OSError as e:
                    code = e.args[0] if e.args else 0
                    if code in WOULDBLOCK_ERRNOS:
                        break
                    self._handle_disconnect(str(e))
                    return
                if not chunk:
                    self._handle_disconnect("Connection closed by server")
                    return
                self._rx_buf.extend(chunk)
                if len(chunk) < 2048:
                    break

        while True:
            nl = self._rx_buf.find(b"\n")
            if nl < 0:
                break
            raw = bytes(self._rx_buf[:nl])
            self._rx_buf = self._rx_buf[nl + 1:]
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            if not raw:
                continue
            self._dispatch_line(raw.decode("utf-8", "replace"))

    def _dispatch_line(self, line):
        try:
            msg = json.loads(line)
        except Exception:
            return
        if isinstance(msg, list):
            for item in msg:
                if isinstance(item, dict):
                    self._handle_message(item)
        elif isinstance(msg, dict):
            self._handle_message(msg)

    def _handle_message(self, msg):
        if "id" in msg and msg["id"] is not None:
            req_id = msg["id"]
            cb = self._pending.pop(req_id, None)
            if cb:
                err = msg.get("error")
                if err is not None:
                    cb(None, str(err))
                else:
                    cb(msg.get("result"), None)
            return
        # Server-initiated notification: refresh full status
        if msg.get("method"):
            self.refresh_status()

    # ── Commands ─────────────────────────────────────────────────────────────

    def refresh_status(self):
        if self._status_pending:
            return
        self._status_pending = True

        def on_status(result, err):
            self._status_pending = False
            if err or result is None:
                return
            self.clients = parse_server_status(result)
            self._notify("clients")

        if not self.call("Server.GetStatus", None, on_status):
            self._status_pending = False

    def set_volume(self, client_id, percent, muted):
        percent = max(0, min(100, int(percent)))
        muted = bool(muted)
        # Optimistic local update
        for c in self.clients:
            if c["id"] == client_id:
                c["volume"] = percent
                c["muted"] = muted
                break
        self.call(
            "Client.SetVolume",
            {
                "id": client_id,
                "volume": {
                    "muted": muted,
                    "percent": percent,
                },
            },
        )
        self._notify("clients")

    def toggle_mute(self, client_id):
        for c in self.clients:
            if c["id"] == client_id:
                self.set_volume(client_id, c["volume"], not c["muted"])
                return
