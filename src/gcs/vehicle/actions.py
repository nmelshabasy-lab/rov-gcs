"""Turns raw input (sticks, buttons, keys) into vehicle actions.

Subscribes: input.state, input.key, control.update.

Publishes (one line each):

* ``vehicle.motion``: {"surge","sway","heave","yaw"}, each -1.0 .. 1.0, every tick.
* ``vehicle.command``: {"type": "arm"|"disarm"|"mode", "mode": "MANUAL"}, on button edges.
* ``admin.request``: {"cmd": "status"}, for hotkeys like "admin:status".
* ``payload.command``: {"payload", "action", "param"}, for "payload:gripper_a:close".
"""
import logging
import queue

log = logging.getLogger(__name__)

MOTION_NAMES = ("surge", "sway", "heave", "yaw")


def clamp(value, low=-1.0, high=1.0):
    return max(low, min(high, value))


def action_to_message(action):
    """'arm' / 'disarm' / 'mode:MANUAL' / 'admin:status' -> (topic, data)."""
    if action == "arm":
        return "vehicle.command", {"type": "arm"}
    if action == "disarm":
        return "vehicle.command", {"type": "disarm"}
    if action.startswith("mode:"):
        return "vehicle.command", {"type": "mode", "mode": action.split(":", 1)[1]}
    if action == "payloads:stop_all":
        return "payload.command", {"type": "stop_all"}
    if action.startswith("payload:"):      # payload:<name>:<action>[:<param>]
        parts = action.split(":")
        message = {"payload": parts[1], "action": parts[2], "param": 0}
        if len(parts) > 3:
            message["param"] = int(parts[3])
        return "payload.command", message
    if action.startswith("admin:"):
        return "admin.request", {"cmd": action.split(":", 1)[1], "args": {}}
    return None, None


class ActionMapper:
    def __init__(self, bus, control_cfg):
        self.bus = bus
        self._load(control_cfg)
        self._keys_down = set()   # only touched from the sampler thread (bus handlers)
        self._prev_pressed = {}
        # The GUI edits bindings and publishes a whole new control dict here. It is applied
        # on the sampler thread, so the mapper never sees a dict change size mid-iteration (R15).
        self._update_q = bus.subscribe_queue("control.update", maxsize=5)
        bus.subscribe("input.state", self.on_state)
        bus.subscribe("input.key", self.on_key)

    def _load(self, control_cfg):
        self.axes = control_cfg["axes"]
        self.keys = control_cfg.get("keys", {})
        self.buttons = control_cfg.get("buttons", {})
        self.hotkeys = control_cfg.get("hotkeys", {})
        self.key_gain = float(control_cfg.get("keyboard_gain", 0.5))

    def _apply_pending_updates(self):
        latest = None
        while True:
            try:
                latest = self._update_q.get_nowait()
            except queue.Empty:
                break
        if latest is not None:
            self._load(latest)
            log.info("Bindings updated")

    def compute_motion(self, state):
        axes = state.get("axes", {})
        motion = {}
        for name in MOTION_NAMES:
            value = 0.0
            for candidate in self.axes.get(name, []):
                if candidate in axes:
                    value = axes[candidate]
                    break
            motion[name] = value
        for key in self._keys_down:
            for name, sign in self.keys.get(key, {}).items():
                motion[name] += sign * self.key_gain
        return {name: round(clamp(v), 3) for name, v in motion.items()}

    def detect_commands(self, state):
        """Rising edges of mapped buttons -> list of actions (e.g. ['arm'])."""
        buttons = state.get("buttons", {})
        fired = []
        for action, names in self.buttons.items():
            pressed = any(buttons.get(n) for n in names)
            if pressed and not self._prev_pressed.get(action, False):
                fired.append(action)
            self._prev_pressed[action] = pressed
        return fired

    def on_state(self, state):
        self._apply_pending_updates()
        self.bus.publish("vehicle.motion", self.compute_motion(state))
        for action in self.detect_commands(state):
            self._emit(action)

    def on_key(self, event):
        key, down = event["key"], event["down"]
        (self._keys_down.add if down else self._keys_down.discard)(key)
        if down and key in self.hotkeys:
            actions = self.hotkeys[key]
            for action in ([actions] if isinstance(actions, str) else actions):
                self._emit(action)

    def _emit(self, action):
        topic, data = action_to_message(action)
        if topic:
            log.info("Action: %s", action)
            self.bus.publish(topic, data)
