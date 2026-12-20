import copy

from gcs.bus.event_bus import EventBus
from gcs.vehicle.actions import ActionMapper

CONTROL = {"axes": {"surge": ["left_stick_y"]}, "keys": {}, "buttons": {"arm": ["options"]},
           "hotkeys": {}}


def test_mapper_applies_bindings_published_by_gui():
    bus = EventBus()
    commands = []
    bus.subscribe("vehicle.command", commands.append)
    mapper = ActionMapper(bus, copy.deepcopy(CONTROL))
    bus.publish("control.update", {"axes": {"surge": ["left_stick_y"]}, "keys": {},
                                   "buttons": {"arm": ["cross"]}, "hotkeys": {}})
    mapper.on_state({"axes": {}, "buttons": {"options": True}})   # old binding: no longer works
    assert commands == []
    mapper.on_state({"axes": {}, "buttons": {"cross": True}})     # new binding: works
    assert commands == [{"type": "arm"}]


def test_hotkey_can_trigger_two_actions():
    bus = EventBus()
    seen = []
    bus.subscribe("vehicle.command", seen.append)
    bus.subscribe("payload.command", seen.append)
    mapper = ActionMapper(bus, {"axes": {}, "keys": {}, "buttons": {},
                                "hotkeys": {"j": ["arm", "payload:pump_a:on"]}})
    mapper.on_key({"key": "j", "down": True})
    assert {"type": "arm"} in seen and len(seen) == 2
