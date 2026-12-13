"""Unit and loopback TCP integration tests for ghac_tulip protocol & clients."""

import json
import os
import socket
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ghac_tulip import mpd_protocol as proto
from ghac_tulip.mpd_client import MpdClient
from ghac_tulip.snapcast_client import SnapcastClient, parse_server_status


class TestMpdProtocol(unittest.TestCase):
    def test_quote_and_build_command(self):
        self.assertEqual(proto.quote('foo "bar" \\ baz'), '"foo \\"bar\\" \\\\ baz"')
        self.assertEqual(proto.build_command("status"), "status")
        self.assertEqual(proto.build_command("play", 3), "play 3")
        self.assertEqual(proto.build_command("pause", True), "pause 1")
        self.assertEqual(proto.build_command("random", False), "random 0")
        self.assertEqual(proto.build_command("lsinfo", "Jazz/Miles Davis"), 'lsinfo "Jazz/Miles Davis"')
        self.assertEqual(proto.build_command("lsinfo", None), "lsinfo")

    def test_parse_ack(self):
        err = proto.parse_ack("ACK [50@0] {play} No such song")
        self.assertIsNotNone(err)
        self.assertEqual(err.code, 50)
        self.assertEqual(err.command_index, 0)
        self.assertEqual(err.command, "play")
        self.assertEqual(err.detail, "No such song")
        self.assertIsNone(proto.parse_ack("OK"))

    def test_split_entries_and_song_from(self):
        lines = [
            "file: Rock/track1.flac",
            "Title: First Song",
            "Artist: The Band",
            "Pos: 0",
            "file: Rock/track2.flac",
            "Pos: 1",
        ]
        pairs = [proto.parse_line(l) for l in lines]
        chunks = proto.split_entries(pairs, proto.SONG_START_KEYS)
        self.assertEqual(len(chunks), 2)
        s0 = proto.song_from(chunks[0])
        s1 = proto.song_from(chunks[1])
        self.assertEqual(s0["display_title"], "First Song")
        self.assertEqual(s1["display_title"], "track2.flac")

    def test_format_clock(self):
        self.assertEqual(proto.format_clock(0), "0:00")
        self.assertEqual(proto.format_clock(65.9), "1:05")
        self.assertEqual(proto.format_clock(3661), "1:01:01")

    def test_song_from_radio_and_is_live_stream(self):
        pairs = [
            ("file", "https://stream.example.com/kexp.mp3"),
            ("Name", "KEXP 90.3 FM"),
            ("Title", "Artist - Track"),
        ]
        song = proto.song_from(pairs)
        self.assertEqual(song["name"], "KEXP 90.3 FM")
        self.assertEqual(song["title"], "Artist - Track")
        self.assertTrue(proto.is_live_stream(song, 0.0))
        self.assertFalse(proto.is_live_stream(song, 180.0))
        local_song = proto.song_from([("file", "Jazz/track.flac"), ("Title", "Track")])
        self.assertFalse(proto.is_live_stream(local_song, 0.0))
        self.assertTrue(proto.is_live_stream(local_song, 0.0, station_name="Custom"))


class TestSnapcastProtocol(unittest.TestCase):
    def test_parse_server_status(self):
        raw = {
            "server": {
                "groups": [
                    {
                        "clients": [
                            {
                                "id": "c1",
                                "connected": True,
                                "config": {"name": "Living Room", "volume": {"percent": 60, "muted": False}},
                                "host": {"name": "pi-living"},
                            },
                            {
                                "id": "c2",
                                "connected": False,
                                "config": {"name": "", "volume": {"percent": 25, "muted": True}},
                                "host": {"name": "kitchen-pi"},
                            },
                        ]
                    }
                ]
            }
        }
        clients = parse_server_status(raw)
        self.assertEqual(len(clients), 2)
        self.assertEqual(clients[0]["name"], "Living Room")
        self.assertEqual(clients[0]["volume"], 60)
        self.assertFalse(clients[0]["muted"])
        self.assertTrue(clients[0]["connected"])
        self.assertEqual(clients[1]["name"], "kitchen-pi")
        self.assertTrue(clients[1]["muted"])
        self.assertFalse(clients[1]["connected"])


class _FakeMpdServer:
    def __init__(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        self.srv.listen(4)
        self.stop_ev = threading.Event()
        self.commands_seen = []
        self.threads = []
        t = threading.Thread(target=self._accept_loop, daemon=True)
        t.start()
        self.threads.append(t)

    def _accept_loop(self):
        self.srv.settimeout(0.2)
        while not self.stop_ev.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            t = threading.Thread(target=self._handle, args=(conn,), daemon=True)
            t.start()
            self.threads.append(t)

    def _handle(self, conn):
        conn.settimeout(0.2)
        conn.sendall(b"OK MPD 0.23.15\n")
        buf = b""
        while not self.stop_ev.is_set():
            try:
                chunk = conn.recv(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.decode("utf-8").strip()
                self.commands_seen.append(cmd)
                if cmd.startswith("idle"):
                    # Stay parked until stopped
                    while not self.stop_ev.is_set():
                        time.sleep(0.05)
                    break
                elif cmd == "status":
                    conn.sendall(b"state: play\nsong: 0\nelapsed: 42.5\nduration: 200.0\nrandom: 1\nOK\n")
                elif cmd == "currentsong":
                    conn.sendall(b"file: Jazz/Blue.flac\nTitle: Blue in Green\nArtist: Miles Davis\nAlbum: Kind of Blue\nOK\n")
                elif cmd == "playlistinfo":
                    conn.sendall(b"file: Jazz/Blue.flac\nTitle: Blue in Green\nArtist: Miles Davis\nPos: 0\nOK\n")
                elif cmd.startswith("lsinfo"):
                    conn.sendall(b"directory: Jazz\nfile: intro.mp3\nTitle: Intro\nOK\n")
                elif cmd == "listplaylists":
                    conn.sendall(
                        b"playlist: radio: SomaFM\nLast-Modified: 2026-01-01T00:00:00Z\n"
                        b"playlist: Favorites\nLast-Modified: 2026-01-01T00:00:00Z\n"
                        b"playlist: radio: KEXP\nLast-Modified: 2026-01-01T00:00:00Z\n"
                        b"OK\n"
                    )
                elif cmd == 'listplaylist "radio: KEXP"':
                    conn.sendall(b"file: https://kexp.streamguys1.com/kexp160.aac\nOK\n")
                elif cmd == 'listplaylist "radio: SomaFM"':
                    conn.sendall(b"file: https://ice1.somafm.com/groovesalad-128-mp3\nOK\n")
                else:
                    conn.sendall(b"OK\n")
        try:
            conn.close()
        except Exception:
            pass

    def close(self):
        self.stop_ev.set()
        try:
            self.srv.close()
        except Exception:
            pass


class _FakeSnapcastServer:
    def __init__(self):
        self.srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.port = self.srv.getsockname()[1]
        self.srv.listen(2)
        self.stop_ev = threading.Event()
        self.volume = 55
        self.muted = False
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        self.srv.settimeout(0.2)
        while not self.stop_ev.is_set():
            try:
                conn, _ = self.srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        conn.settimeout(0.2)
        buf = b""
        while not self.stop_ev.is_set():
            try:
                chunk = conn.recv(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                req = json.loads(line.decode("utf-8"))
                method = req.get("method")
                req_id = req.get("id")
                if method == "Server.GetStatus":
                    resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "server": {
                                "groups": [{
                                    "clients": [{
                                        "id": "living",
                                        "connected": True,
                                        "config": {
                                            "name": "Living Room",
                                            "volume": {"percent": self.volume, "muted": self.muted},
                                        },
                                        "host": {"name": "living-pi"},
                                    }]
                                }]
                            }
                        },
                    }
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
                elif method == "Client.SetVolume":
                    vol = req["params"]["volume"]
                    self.volume = vol["percent"]
                    self.muted = vol["muted"]
                    resp = {"jsonrpc": "2.0", "id": req_id, "result": {"volume": vol}}
                    conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
        try:
            conn.close()
        except Exception:
            pass

    def close(self):
        self.stop_ev.set()
        try:
            self.srv.close()
        except Exception:
            pass


class TestLoopbackClients(unittest.TestCase):
    def test_mpd_client_loopback(self):
        srv = _FakeMpdServer()
        events = []
        client = MpdClient(on_change=lambda k: events.append(k))
        try:
            client.configure("127.0.0.1", srv.port)
            deadline = time.time() + 2.0
            while time.time() < deadline:
                client.poll()
                if "library" in events and "queue" in events and "player" in events and "radio" in events:
                    break
                time.sleep(0.02)
            self.assertEqual(client.connection_state, "connected")
            self.assertEqual(client.player_state["state"], "play")
            self.assertEqual(client.player_state["song"]["title"], "Blue in Green")
            self.assertTrue(client.player_state["random"])
            self.assertEqual(len(client.queue), 1)
            self.assertEqual(len(client.library_entries), 2)
            self.assertTrue(client.library_entries[0]["is_dir"])

            # Radio stations: filtered to "radio: " prefix, sorted alphabetically, read-only
            self.assertEqual(len(client.radio_stations), 2)
            self.assertEqual(client.radio_stations[0]["name"], "KEXP")
            self.assertEqual(client.radio_stations[0]["playlist_name"], "radio: KEXP")
            self.assertEqual(client.radio_stations[0]["url"], "https://kexp.streamguys1.com/kexp160.aac")
            self.assertEqual(client.radio_stations[1]["name"], "SomaFM")
            self.assertEqual(
                client.station_name_for_url("https://kexp.streamguys1.com/kexp160.aac"),
                "KEXP",
            )

            # Playing a radio station sends clear -> load -> play 0
            before_idx = len(srv.commands_seen)
            client.play_radio_station("radio: KEXP")
            deadline = time.time() + 1.0
            while time.time() < deadline:
                client.poll()
                if len(srv.commands_seen) >= before_idx + 3:
                    break
                time.sleep(0.02)
            self.assertEqual(
                srv.commands_seen[before_idx:before_idx + 3],
                ["clear", 'load "radio: KEXP"', "play 0"],
            )
            self.assertFalse(hasattr(client, "add_radio_station"))
            self.assertFalse(hasattr(client, "remove_radio_station"))
        finally:
            client.close()
            srv.close()

    def test_snapcast_client_loopback(self):
        srv = _FakeSnapcastServer()
        events = []
        client = SnapcastClient(on_change=lambda k: events.append(k))
        try:
            client.configure("127.0.0.1", srv.port)
            deadline = time.time() + 2.0
            while time.time() < deadline:
                client.poll()
                if "clients" in events:
                    break
                time.sleep(0.02)
            self.assertEqual(client.connection_state, "connected")
            self.assertEqual(len(client.clients), 1)
            self.assertEqual(client.clients[0]["volume"], 55)

            client.set_volume("living", 80, True)
            deadline = time.time() + 1.0
            while time.time() < deadline and srv.volume != 80:
                client.poll()
                time.sleep(0.02)
            self.assertEqual(srv.volume, 80)
            self.assertTrue(srv.muted)
        finally:
            client.close()
            srv.close()


if __name__ == "__main__":
    unittest.main()
