from gcs.input.bindings import (
    LearnDetector,
    add_binding,
    bindings_from_control,
    find_conflicts,
    parse_input,
    remove_binding,
)

BASE = {
    "axes": {"surge": ["left_stick_y"], "sway": ["left_stick_x"], "heave": [], "yaw": []},
    "keys": {"w": {"surge": 1}, "s": {"surge": -1}},
    "buttons": {"arm": ["options"], "payload:gripper_a:close": ["r1"]},
    "hotkeys": {"f1": "arm"},
}


def test_bindings_listed_in_mapper_shape():
    pairs = bindings_from_control(BASE)
    assert ("axis:left_stick_y", "surge") in pairs
    assert ("key:w", "surge+") in pairs and ("key:s", "surge-") in pairs
    assert ("button:r1", "payload:gripper_a:close") in pairs
    assert ("key:f1", "arm") in pairs


def test_parse_input_rejects_nonsense():
    assert parse_input("button:l1") == ("button", "l1")
    for bad in ("l1", "joy:l1", "button:", ""):
        try:
            parse_input(bad)
            raise AssertionError(f"accepted {bad!r}")
        except ValueError:
            pass


def test_add_then_remove_binding_round_trips():
    control = {"axes": {}, "keys": {}, "buttons": {}, "hotkeys": {}}
    assert add_binding(control, "button:cross", "arm") is True
    assert add_binding(control, "button:cross", "arm") is False      # already there
    assert ("button:cross", "arm") in bindings_from_control(control)
    assert remove_binding(control, "button:cross", "arm") is True
    assert bindings_from_control(control) == []


def test_conflict_two_actions_on_one_button():
    control = {"axes": {}, "keys": {}, "buttons": {"arm": ["cross"]}, "hotkeys": {}}
    add_binding(control, "button:cross", "payload:pump_a:on")
    assert find_conflicts(control) == {"button:cross": ["arm", "payload:pump_a:on"]}


def test_conflict_key_used_for_motion_and_command():
    control = {"axes": {}, "keys": {}, "buttons": {}, "hotkeys": {}}
    add_binding(control, "key:w", "surge+")
    add_binding(control, "key:w", "arm")
    assert "key:w" in find_conflicts(control)


def test_no_conflict_in_default_style_config():
    assert find_conflicts(BASE) == {}


def test_invalid_binding_shapes_refused():
    control = {"axes": {}, "keys": {}, "buttons": {}, "hotkeys": {}}
    for inp, action in (("button:x", "surge"), ("axis:x", "arm"), ("axis:x", "surge+")):
        try:
            add_binding(control, inp, action)
            raise AssertionError(f"accepted {inp} -> {action}")
        except ValueError:
            pass


def test_learn_detects_next_button_not_resting_state():
    det = LearnDetector()
    assert det.feed_state({"axes": {"left_stick_x": 0.3}, "buttons": {"cross": False}}) is None
    assert det.feed_state({"axes": {"left_stick_x": 0.3}, "buttons": {"cross": False}}) is None
    assert det.feed_state({"axes": {"left_stick_x": 0.3}, "buttons": {"cross": True}}) \
        == "button:cross"


def test_learn_detects_axis_crossing_threshold_and_triggers():
    det = LearnDetector()
    det.feed_state({"axes": {"l2": -1.0, "left_stick_y": 0.0}, "buttons": {}})
    assert det.feed_state({"axes": {"l2": -1.0, "left_stick_y": 0.1}, "buttons": {}}) is None
    assert det.feed_state({"axes": {"l2": 1.0, "left_stick_y": 0.1}, "buttons": {}}) \
        == "axis:l2"


def test_learn_detects_keys():
    assert LearnDetector.feed_key("f5") == "key:f5"
