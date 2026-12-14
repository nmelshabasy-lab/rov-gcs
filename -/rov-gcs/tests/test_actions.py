from gcs.bus.event_bus import EventBus

from gcs.vehicle.actions import ActionMapper, action_to_message

CFG = {
    "keyboard_gain": 0.5,
    "axes": {"surge": ["left_stick_y", "surge"], "sway": ["left_stick_x"],
             "heave": ["right_stick_y"], "yaw": ["right_stick_x"]},
    "keys": {"w": {"surge": 1}, "s": {"surge": -1}},
    "buttons": {"arm": ["options"], "mode:MANUAL": ["triangle"]},
    "hotkeys": {"f1": "arm", "f8": "admin:status"},
}


def make():
    bus = EventBus()
    return bus, ActionMapper(bus, CFG)


def test_stick_maps_to_motion():
    _, m = make()
    motion = m.compute_motion({"axes": {"left_stick_y": 0.7, "right_stick_x": -0.2}})
    assert motion == {"surge": 0.7, "sway": 0.0, "heave": 0.0, "yaw": -0.2}


def test_fallback_axis_name_from_other_profile():
    _, m = make()
    assert m.compute_motion({"axes": {"surge": 0.4}})["surge"] == 0.4


def test_keyboard_adds_gain_and_clamps():
    _, m = make()
    m.on_key({"key": "w", "down": True})
    assert m.compute_motion({"axes": {}})["surge"] == 0.5
    assert m.compute_motion({"axes": {"left_stick_y": 0.9}})["surge"] == 1.0
    m.on_key({"key": "w", "down": False})
    assert m.compute_motion({"axes": {}})["surge"] == 0.0


def test_button_fires_once_per_press():
    _, m = make()
    assert m.detect_commands({"buttons": {"options": True}}) == ["arm"]
    assert m.detect_commands({"buttons": {"options": True}}) == []   # held, no repeat
    assert m.detect_commands({"buttons": {"options": False}}) == []
    assert m.detect_commands({"buttons": {"options": True}}) == ["arm"]


def test_hotkey_publishes_commands():
    bus, m = make()
    cmds, admin = [], []
    bus.subscribe("vehicle.command", cmds.append)
    bus.subscribe("admin.request", admin.append)
    m.on_key({"key": "f1", "down": True})
    m.on_key({"key": "f8", "down": True})
    assert cmds == [{"type": "arm"}]
    assert admin == [{"cmd": "status", "args": {}}]


def test_action_to_message():
    assert action_to_message("mode:MANUAL") == ("vehicle.command", {"type": "mode", "mode": "MANUAL"})
    assert action_to_message("nonsense") == (None, None)
