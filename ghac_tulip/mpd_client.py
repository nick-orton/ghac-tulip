"""Non-blocking dual-socket MPD client for MicroPython and CPython."""

import errno
import select
import socket
import time

from . import mpd_protocol as proto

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


class _NonBlockingLineConn:
    """One non-blocking line-oriented TCP connection to MPD."""

    def __init__(self):
        self.sock = None
        self.phase = "closed"  # closed | connecting | greeting | ready
        self.rx_buf = bytearray()
        self.tx_buf = bytearray()
        self.server_version = ""
        self.last_error = ""
        self.connect_started_ms = 0

    def connect(self, host, port):
        self.close()
        self.last_error = ""
        self.connect_started_ms = _now_ms()
        try:
            infos = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
            addr = infos[0][-1]
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.setblocking(False)
            try:
                s.connect(addr)
                self.phase = "greeting"
            except OSError as e:
                code = e.args[0] if e.args else 0
                if code in INPROGRESS_ERRNOS:
                    self.phase = "connecting"
                else:
                    s.close()
                    self.last_error = str(e)
                    return False
            self.sock = s
            return True
        except Exception as e:
            self.last_error = str(e)
            return False

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except Exception:
                pass
            self.sock = None
        self.phase = "closed"
        self.rx_buf = bytearray()
        self.tx_buf = bytearray()

    def send_line(self, line):
        if self.sock is None or self.phase != "ready":
            return False
        self.tx_buf.extend((line + "\n").encode("utf-8"))
        self._flush_tx()
        return True

    def _flush_tx(self):
        if not self.tx_buf or self.sock is None:
            return True
        try:
            n = self.sock.send(self.tx_buf)
            if n and n > 0:
                self.tx_buf = self.tx_buf[n:]
            return True
        except OSError as e:
            code = e.args[0] if e.args else 0
            if code in WOULDBLOCK_ERRNOS:
                return True
            self.last_error = str(e)
            self.close()
            return False

    def poll_lines(self):
        """Advance connection state and return any complete decoded lines."""
        lines = []
        if self.sock is None:
            return lines

        if self.phase == "connecting":
            if _diff_ms(_now_ms(), self.connect_started_ms) > 5000:
                self.last_error = "Connection timed out"
                self.close()
                return lines
            try:
                _, w, x = select.select([], [self.sock], [self.sock], 0)
            except Exception as e:
                self.last_error = str(e)
                self.close()
                return lines
            if x:
                self.last_error = "Connection failed"
                self.close()
                return lines
            if w:
                # Verify connect succeeded
                try:
                    err = self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
                except Exception:
                    err = 0
                if err != 0:
                    self.last_error = "Socket error %d" % err
                    self.close()
                    return lines
                self.phase = "greeting"
            else:
                return lines

        if self.tx_buf:
            if not self._flush_tx():
                return lines

        # Read available bytes
        try:
            r, _, x = select.select([self.sock], [], [self.sock], 0)
        except Exception as e:
            self.last_error = str(e)
            self.close()
            return lines

        if x:
            self.last_error = "Socket error"
            self.close()
            return lines

        if r:
            while True:
                try:
                    chunk = self.sock.recv(2048)
                except OSError as e:
                    code = e.args[0] if e.args else 0
                    if code in WOULDBLOCK_ERRNOS:
                        break
                    self.last_error = str(e)
                    self.close()
                    return lines
                if not chunk:
                    self.last_error = "Connection closed by server"
                    self.close()
                    return lines
                self.rx_buf.extend(chunk)
                if len(chunk) < 2048:
                    break

        while True:
            nl = self.rx_buf.find(b"\n")
            if nl < 0:
                break
            raw = bytes(self.rx_buf[:nl])
            self.rx_buf = self.rx_buf[nl + 1:]
            if raw.endswith(b"\r"):
                raw = raw[:-1]
            line = raw.decode("utf-8", "replace")
            if self.phase == "greeting":
                if line.startswith(proto.GREETING_PREFIX):
                    self.server_version = line[len(proto.GREETING_PREFIX):]
                    self.phase = "ready"
                else:
                    self.last_error = "Unexpected greeting: " + line
                    self.close()
                    return []
            else:
                lines.append(line)

        return lines


class MpdClient:
    """Non-blocking dual-socket MPD client with reconnect and state cache."""

    IDLE_CMD = "idle player playlist options stored_playlist"

    def __init__(self, on_change=None):
        self.host = ""
        self.port = 6600
        self.on_change = on_change

        self._cmd = _NonBlockingLineConn()
        self._idle = _NonBlockingLineConn()

        self.connection_state = "disconnected"  # disconnected | connecting | connected
        self.status_message = "Not configured"
        self.last_error = ""

        # Reconnect backoff
        self._backoff_ms = 1000
        self._next_reconnect_ms = 0
        self._last_ping_ms = 0

        # Command pipeline
        self._cmd_queue = []      # list of (cmd_str, callback)
        self._inflight = None     # (cmd_str, callback, pairs_list, sent_ms)
        self._idle_waiting = False
        self._idle_pairs = []

        # Cached state
        self.player_state = {
            "state": "stop",      # play | pause | stop
            "song": {
                "title": "",
                "artist": "",
                "album": "",
                "name": "",
                "file": "",
                "display_title": "",
            },
            "elapsed": 0.0,
            "total": 0.0,
            "song_pos": -1,
            "random": False,
            "error": "",
            "updated_ms": _now_ms(),
        }
        self.queue = []           # list of {"pos": int, "song": dict}
        self.queue_files = set()
        self.library_path = ""
        self.library_entries = []  # list of {"name", "path", "is_dir", "song"}
        self.radio_stations = []   # list of {"name", "playlist_name", "url"}
        self._radio_gen = 0
        self._status_cache = {}

    def configure(self, host, port=6600):
        host = (host or "").strip()
        port = int(port) if port else 6600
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
        self._cmd.close()
        self._idle.close()
        self._cmd_queue = []
        self._inflight = None
        self._idle_waiting = False
        self._idle_pairs = []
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
        self.connection_state = "connecting"
        self.status_message = "Connecting to %s:%d..." % (self.host, self.port)
        self._cmd_queue = []
        self._inflight = None
        self._idle_waiting = False
        self._idle_pairs = []
        ok1 = self._cmd.connect(self.host, self.port)
        ok2 = self._idle.connect(self.host, self.port) if ok1 else False
        if not (ok1 and ok2):
            self._handle_disconnect(self._cmd.last_error or self._idle.last_error or "Connect failed")
            return
        self._notify("connection")

    def _handle_disconnect(self, reason):
        self._cmd.close()
        self._idle.close()
        self._cmd_queue = []
        self._inflight = None
        self._idle_waiting = False
        self._idle_pairs = []
        self.last_error = reason
        self.connection_state = "disconnected"
        self.status_message = "Disconnected: %s" % reason if reason else "Disconnected"
        self._next_reconnect_ms = _now_ms() + self._backoff_ms
        self._backoff_ms = min(self._backoff_ms * 2, 15000)
        self._notify("connection")

    def enqueue_command(self, cmd_str, callback=None):
        if self._cmd.phase != "ready":
            return False
        self._cmd_queue.append((cmd_str, callback))
        self._pump_commands()
        return True

    def _pump_commands(self):
        if self._inflight is not None or not self._cmd_queue or self._cmd.phase != "ready":
            return
        cmd_str, cb = self._cmd_queue.pop(0)
        if self._cmd.send_line(cmd_str):
            self._inflight = (cmd_str, cb, [], _now_ms())
        else:
            self._handle_disconnect(self._cmd.last_error or "Write failed")

    def poll(self):
        """Call periodically (e.g. every 50 ms) from the main/LVGL loop."""
        if not self.host:
            return

        now = _now_ms()

        if self.connection_state == "disconnected":
            if _diff_ms(now, self._next_reconnect_ms) >= 0:
                self._start_connect()
            return

        was_cmd_ready = self._cmd.phase == "ready"
        was_idle_ready = self._idle.phase == "ready"

        cmd_lines = self._cmd.poll_lines()
        idle_lines = self._idle.poll_lines()

        if self._cmd.phase == "closed" or self._idle.phase == "closed":
            reason = self._cmd.last_error or self._idle.last_error or "Connection lost"
            self._handle_disconnect(reason)
            return

        # Transition to connected once both greetings are received
        if self.connection_state != "connected" and self._cmd.phase == "ready" and self._idle.phase == "ready":
            self.connection_state = "connected"
            self.status_message = "Connected (MPD %s)" % self._cmd.server_version
            self.last_error = ""
            self._backoff_ms = 1000
            self._last_ping_ms = now
            self._notify("connection")
            self.refresh_all()
            self._start_idle()
        elif (not was_idle_ready) and self._idle.phase == "ready" and self.connection_state == "connected":
            self._start_idle()

        # Process command responses
        for line in cmd_lines:
            if self._inflight is None:
                continue
            cmd_str, cb, pairs, _ = self._inflight
            if line == proto.OK:
                self._inflight = None
                if cb:
                    try:
                        cb(pairs, None)
                    except Exception:
                        pass
                self._pump_commands()
            elif line.startswith("ACK"):
                err = proto.parse_ack(line)
                self._inflight = None
                if cb:
                    try:
                        cb(None, err)
                    except Exception:
                        pass
                self._pump_commands()
            else:
                pair = proto.parse_line(line)
                if pair is not None:
                    pairs.append(pair)

        # Command timeout check (5s)
        if self._inflight is not None:
            if _diff_ms(now, self._inflight[3]) > 5000:
                self._handle_disconnect("Command timeout")
                return

        # Process idle responses
        for line in idle_lines:
            if not self._idle_waiting:
                continue
            if line == proto.OK:
                subsystems = [v for k, v in self._idle_pairs if k == "changed"]
                self._idle_pairs = []
                self._idle_waiting = False
                self._on_idle_changed(subsystems)
                self._start_idle()
            elif line.startswith("ACK"):
                self._idle_pairs = []
                self._idle_waiting = False
                self._start_idle()
            else:
                pair = proto.parse_line(line)
                if pair is not None:
                    self._idle_pairs.append(pair)

        # Periodic ping on command socket every 25s to keep alive
        if self.connection_state == "connected" and self._inflight is None and not self._cmd_queue:
            if _diff_ms(now, self._last_ping_ms) > 25000:
                self._last_ping_ms = now
                self.enqueue_command("ping")

        self._pump_commands()

    def _start_idle(self):
        if self._idle.phase == "ready" and not self._idle_waiting:
            self._idle_pairs = []
            if self._idle.send_line(self.IDLE_CMD):
                self._idle_waiting = True

    def _on_idle_changed(self, subsystems):
        if not subsystems:
            return
        if "player" in subsystems or "options" in subsystems:
            self.refresh_player()
        if "playlist" in subsystems:
            self.refresh_queue()
            self.refresh_player()
        if "stored_playlist" in subsystems:
            self.refresh_radio_stations()

    # ── High-level queries ───────────────────────────────────────────────────

    def refresh_all(self):
        self.refresh_player()
        self.refresh_queue()
        self.browse(self.library_path)
        self.refresh_radio_stations()

    def refresh_player(self):
        def on_status(pairs, err):
            if err or pairs is None:
                return
            st = {}
            for k, v in pairs:
                st[k] = v
            self._status_cache = st
            self.enqueue_command("currentsong", on_current)

        def on_current(pairs, err):
            if err or pairs is None:
                return
            st = self._status_cache
            raw_state = st.get("state", "stop")
            if raw_state not in ("play", "pause", "stop"):
                raw_state = "stop"
            try:
                song_pos = int(st["song"]) if "song" in st else -1
            except Exception:
                song_pos = -1
            self.player_state = {
                "state": raw_state,
                "song": proto.song_from(pairs),
                "elapsed": proto.parse_duration(st.get("elapsed")),
                "total": proto.parse_duration(st.get("duration")),
                "song_pos": song_pos,
                "random": st.get("random") == "1",
                "error": st.get("error", ""),
                "updated_ms": _now_ms(),
            }
            self._notify("player")

        self.enqueue_command("status", on_status)

    def refresh_queue(self):
        def on_pl(pairs, err):
            if err or pairs is None:
                return
            entries = []
            files = set()
            chunks = proto.split_entries(pairs, proto.SONG_START_KEYS)
            for idx, chunk in enumerate(chunks):
                song = proto.song_from(chunk)
                pos_str = proto.first_value(chunk, "Pos", "")
                try:
                    pos = int(pos_str) if pos_str else idx
                except Exception:
                    pos = idx
                entries.append({"pos": pos, "song": song})
                if song["file"]:
                    files.add(song["file"])
            self.queue = entries
            self.queue_files = files
            self._notify("queue")

        self.enqueue_command("playlistinfo", on_pl)

    def browse(self, path=""):
        target = path or ""

        def on_ls(pairs, err):
            if err or pairs is None:
                return
            entries = []
            chunks = proto.split_entries(pairs, proto.LISTING_START_KEYS)
            for chunk in chunks:
                head_k, head_v = chunk[0]
                if head_k == "directory":
                    entries.append({
                        "name": proto.basename(head_v),
                        "path": head_v,
                        "is_dir": True,
                        "song": None,
                    })
                elif head_k == "file":
                    entries.append({
                        "name": proto.basename(head_v),
                        "path": head_v,
                        "is_dir": False,
                        "song": proto.song_from(chunk),
                    })
            self.library_path = target
            self.library_entries = entries
            self._notify("library")

        cmd = proto.build_command("lsinfo", target if target else None)
        self.enqueue_command(cmd, on_ls)

    def browse_up(self):
        if not self.library_path:
            return
        idx = self.library_path.rfind("/")
        parent = self.library_path[:idx] if idx >= 0 else ""
        self.browse(parent)

    def refresh_radio_stations(self):
        """Fetch read-only radio stations from MPD stored playlists ('radio: <Name>')."""
        self._radio_gen += 1
        gen = self._radio_gen
        prefix = proto.RADIO_PLAYLIST_PREFIX

        def on_playlists(pairs, err):
            if gen != self._radio_gen or err or pairs is None:
                return
            stations = []
            for k, v in pairs:
                if k == "playlist" and v.startswith(prefix):
                    display_name = v[len(prefix):]
                    if display_name:
                        stations.append({
                            "name": display_name,
                            "playlist_name": v,
                            "url": "",
                        })
            stations.sort(key=lambda s: s["name"].lower())
            if not stations:
                self.radio_stations = []
                self._notify("radio")
                return

            pending = [len(stations)]

            def make_cb(station):
                def on_contents(c_pairs, c_err):
                    if gen != self._radio_gen:
                        return
                    if not c_err and c_pairs:
                        station["url"] = proto.first_value(c_pairs, "file", "")
                    pending[0] -= 1
                    if pending[0] <= 0:
                        self.radio_stations = stations
                        self._notify("radio")
                return on_contents

            for st in stations:
                self.enqueue_command(
                    proto.build_command("listplaylist", st["playlist_name"]),
                    make_cb(st),
                )

        self.enqueue_command("listplaylists", on_playlists)

    def play_radio_station(self, playlist_name):
        """Clear the queue, load the stored radio playlist, and start playback at 0."""
        self.enqueue_command("clear")
        self.enqueue_command(proto.build_command("load", playlist_name))
        self.enqueue_command(proto.build_command("play", 0))

    def station_name_for_url(self, url):
        if not url:
            return ""
        for st in self.radio_stations:
            if st["url"] == url:
                return st["name"]
        return ""

    # ── Playback & queue mutations ───────────────────────────────────────────

    def play(self, pos=None):
        cmd = "play" if pos is None else proto.build_command("play", int(pos))
        self.enqueue_command(cmd)

    def pause(self):
        self.enqueue_command(proto.build_command("pause", True))

    def toggle_play_pause(self):
        if self.player_state["state"] == "play":
            self.pause()
        else:
            self.play()

    def next_track(self):
        self.enqueue_command("next")

    def previous_track(self):
        self.enqueue_command("previous")

    def toggle_random(self):
        self.enqueue_command(proto.build_command("random", not self.player_state["random"]))

    def delete(self, pos):
        self.enqueue_command(proto.build_command("delete", int(pos)))

    def delete_many(self, positions):
        for pos in sorted(set(positions), reverse=True):
            self.delete(pos)

    def clear(self):
        self.enqueue_command("clear")

    def move(self, from_pos, to_pos):
        self.enqueue_command(proto.build_command("move", int(from_pos), int(to_pos)))

    def add(self, uri):
        self.enqueue_command(proto.build_command("add", uri))

    def current_elapsed(self):
        ps = self.player_state
        elapsed = ps["elapsed"]
        if ps["state"] == "play":
            delta = _diff_ms(_now_ms(), ps["updated_ms"]) / 1000.0
            if delta > 0:
                elapsed += delta
        if ps["total"] > 0 and elapsed > ps["total"]:
            elapsed = ps["total"]
        return elapsed
