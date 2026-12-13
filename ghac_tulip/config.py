"""Persistent JSON settings for ghac-tulip."""

import json

DEFAULT_CONFIG_PATH = "/user/ghac_config.json"

DEFAULTS = {
    "mpd_host": "",
    "mpd_port": 6600,
    "snapcast_host": "",
    "snapcast_port": 1705,
    "theme": "Turquoise",
    "wifi_ssid": "",
    "wifi_password": "",
}


def load_config(path=DEFAULT_CONFIG_PATH):
    cfg = dict(DEFAULTS)
    try:
        with open(path, "r") as f:
            data = json.load(f)
        if isinstance(data, dict):
            for k in DEFAULTS:
                if k in data:
                    cfg[k] = data[k]
    except Exception:
        pass
    # Normalize ports to ints
    for port_key, default_port in (("mpd_port", 6600), ("snapcast_port", 1705)):
        try:
            p = int(cfg[port_key])
            cfg[port_key] = p if 1 <= p <= 65535 else default_port
        except Exception:
            cfg[port_key] = default_port
    return cfg


def save_config(cfg, path=DEFAULT_CONFIG_PATH):
    out = dict(DEFAULTS)
    for k in DEFAULTS:
        if k in cfg:
            out[k] = cfg[k]
    with open(path, "w") as f:
        json.dump(out, f)
    return out
