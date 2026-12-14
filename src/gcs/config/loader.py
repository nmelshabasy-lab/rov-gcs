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
}


def _merge(base, override):
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value)
        else:
            base[key] = value
    return base


def load_config(path="config/config.json"):
    cfg = copy.deepcopy(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    except FileNotFoundError:
        log.warning("Config %s not found, using defaults", path)
    return cfg
