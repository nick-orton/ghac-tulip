"""Pure parsing and serialization for the MPD text protocol.

Zero socket/hardware dependencies so it can be unit-tested on desktop Python
and run directly on MicroPython.
"""

OK = "OK"
GREETING_PREFIX = "OK MPD "
RADIO_PLAYLIST_PREFIX = "radio: "
SONG_START_KEYS = ("file",)
LISTING_START_KEYS = ("file", "directory", "playlist")


class MpdAckError(Exception):
    def __init__(self, code, command_index, command, detail):
        self.code = code
        self.command_index = command_index
        self.command = command
        self.detail = detail
        super().__init__("MPD error %d from '%s': %s" % (code, command, detail))


def quote(arg):
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"')
    return '"' + escaped + '"'


def build_command(name, *args):
    parts = [name]
    for arg in args:
        if arg is None:
            continue
        if isinstance(arg, bool):
            parts.append("1" if arg else "0")
        elif isinstance(arg, str):
            parts.append(quote(arg))
        else:
            parts.append(str(arg))
    return " ".join(parts)


def parse_ack(line):
    """Parse `ACK [code@idx] {cmd} detail` without regex for MicroPython speed."""
    if not line.startswith("ACK"):
        return None
    lb = line.find("[")
    rb = line.find("]", lb + 1) if lb >= 0 else -1
    lc = line.find("{", rb + 1) if rb >= 0 else -1
    rc = line.find("}", lc + 1) if lc >= 0 else -1
    if lb < 0 or rb < 0 or lc < 0 or rc < 0:
        return MpdAckError(-1, -1, "", line)
    code_idx = line[lb + 1:rb]
    if "@" in code_idx:
        c_str, i_str = code_idx.split("@", 1)
    else:
        c_str, i_str = code_idx, "-1"
    try:
        code = int(c_str)
    except ValueError:
        code = -1
    try:
        idx = int(i_str)
    except ValueError:
        idx = -1
    cmd = line[lc + 1:rc]
    detail = line[rc + 1:].strip()
    return MpdAckError(code, idx, cmd, detail)


def parse_line(line):
    idx = line.find(":")
    if idx <= 0:
        return None
    key = line[:idx]
    val = line[idx + 1:]
    if val.startswith(" "):
        val = val[1:]
    return (key, val)


def split_entries(pairs, start_keys):
    out = []
    current = []
    for k, v in pairs:
        if k in start_keys and current:
            out.append(current)
            current = []
        current.append((k, v))
    if current:
        out.append(current)
    return out


def first_value(pairs, key, default=""):
    for k, v in pairs:
        if k == key:
            return v
    return default


def parse_duration(raw):
    if not raw:
        return 0.0
    try:
        val = float(raw)
        return val if val >= 0.0 else 0.0
    except Exception:
        return 0.0


def basename(path):
    idx = path.rfind("/")
    return path[idx + 1:] if idx >= 0 else path


def song_from(chunk):
    file_path = first_value(chunk, "file", "")
    title = first_value(chunk, "Title", "")
    artist = first_value(chunk, "Artist", "")
    album = first_value(chunk, "Album", "")
    name = first_value(chunk, "Name", "")
    return {
        "title": title,
        "artist": artist,
        "album": album,
        "name": name,
        "file": file_path,
        "display_title": title if title else (name if name else basename(file_path)),
    }


def is_live_stream(song, total, station_name=""):
    if total and total > 0:
        return False
    if station_name or song.get("name"):
        return True
    file_path = song.get("file", "")
    return file_path.startswith("http://") or file_path.startswith("https://")


def format_clock(seconds):
    total = int(seconds)
    if total < 0:
        total = 0
    hours = total // 3600
    minutes = (total % 3600) // 60
    secs = total % 60
    if hours > 0:
        return "%d:%02d:%02d" % (hours, minutes, secs)
    return "%d:%02d" % (minutes, secs)
