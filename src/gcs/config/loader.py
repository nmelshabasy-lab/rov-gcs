"""Load the JSON config file, merging over defaults."""
import copy
import json
import logging

log = logging.getLogger(__name__)

DEFAULTS = {
    "input": {"sample_rate_hz": 50, "deadzone": 0.1, "default_profile": "default"},
    "profiles_file": "config/profiles.json",
    "logging": {"level": "INFO", "file": "logs/gcs.log", "max_bytes": 1000000, "backup_count": 3},
    "vehicle": {
        "connection": "udpin:0.0.0.0:14550",
        "control_rate_hz": 20,
        "telemetry_rate_hz": 2,
        "input_timeout_s": 1.0,
        "link_timeout_s": 3.0,
        "command_timeout_s": 3.0,
    },
    "control": {
        "keyboard_gain": 0.5,
        "axes": {
            "surge": ["left_stick_y", "surge"],
            "sway": ["left_stick_x", "sway"],
            "heave": ["right_stick_y", "heave"],
            "yaw": ["right_stick_x", "yaw"],
        },
        "keys": {},
        "buttons": {},
        "hotkeys": {},
    },
    "admin": {"host": "127.0.0.1", "port": 5001, "token": "change-me", "services": []},
    "mnflty": {"host": "127.0.0.1", "port": 5000, "heartbeat_s": 1.0, "timeout_s": 1.0,
               "backoff_min_s": 0.5, "backoff_max_s": 8.0},
    "bridge": {"host": "127.0.0.1", "port": 5000, "serial_port": "socket://127.0.0.1:7000",
               "baud": 115200, "settle_s": 0.0, "retry_min_s": 0.5, "retry_max_s": 5.0,
               "traffic_log": "logs/mnflty_traffic.log"},
    "gui": {"refresh_ms": 50, "camera_slots": [0, 1, 2, 3], "payload_status_s": 2.0},
    "video": {"listen_host": "0.0.0.0", "listen_port": 5600, "offline_after_s": 1.0,
              "stats_period_s": 1.0,
              "streamer": {"dest_host": "127.0.0.1", "dest_port": 5600, "cameras": []}},
}


def _merge(base, override):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def save_section(path, section, value):
    """Rewrite ONE top-level section of the config file, leaving everything else untouched."""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    data[section] = value
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def load_config(path="config/config.json"):
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    except FileNotFoundError:
        log.warning("Config %s not found, using defaults", path)
    return cfg
