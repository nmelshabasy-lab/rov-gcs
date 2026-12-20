"""Binding model (R6, R7, R9): which input triggers which action. Pure logic, no GUI.

An INPUT is written as "button:<name>", "axis:<name>" or "key:<name>", for example
"button:l1", "axis:left_stick_y", "key:w".

An ACTION is one of:
  surge / sway / heave / yaw            axis actions (a stick drives the motion)
  surge+ surge- sway+ ... yaw-          key actions (a key adds motion while held)
  arm, disarm, mode:<NAME>              vehicle commands
  payload:<gripper_a|...>:<open|...>    payload commands, payloads:stop_all, admin:status

Bindings are stored in the "control" section of config/config.json, in exactly the shape the
ActionMapper already reads, so the mapper does not need to know about this module.
"""
import copy

MOTION = ("surge", "sway", "heave", "yaw")
PAYLOAD_ACTIONS = {
    "gripper_a": ("open", "close", "stop"),
    "gripper_b": ("open", "close", "stop"),
    "pump_a": ("on", "off"),
    "pump_b": ("on", "off"),
}
AXIS_THRESHOLD = 0.6


def _catalogue():
    items = [(m, f"{m.capitalize()} (stick axis)") for m in MOTION]
    for m in MOTION:
        items.append((f"{m}+", f"{m.capitalize()} + (key)"))
        items.append((f"{m}-", f"{m.capitalize()} - (key)"))
    items += [("arm", "Arm"), ("disarm", "Disarm")]
    items += [(f"mode:{m}", f"Flight mode {m}") for m in ("MANUAL", "STABILIZE", "ALT_HOLD")]
    for payload, actions in PAYLOAD_ACTIONS.items():
        for a in actions:
            items.append((f"payload:{payload}:{a}", f"{payload} {a}"))
    items += [("payloads:stop_all", "Stop all payloads"), ("admin:status", "Admin status")]
    return items


ACTIONS = _catalogue()
ACTION_LABELS = dict(ACTIONS)


def input_id(kind, name):
    if kind not in ("button", "axis", "key"):
        raise ValueError(f"unknown input kind {kind!r}")
    return f"{kind}:{name}"


def parse_input(text):
    """'button:l1' -> ('button', 'l1'). Raises ValueError for anything else."""
    kind, sep, name = text.strip().partition(":")
    if not sep or kind not in ("button", "axis", "key") or not name:
        raise ValueError(f"input must look like button:<name>, axis:<name> or key:<name>: {text!r}")
    return kind, name


def _motion_key_action(motion):
    """'surge+' -> ('surge', 1); 'surge' -> None."""
    if len(motion) >= 2 and motion[-1] in "+-" and motion[:-1] in MOTION:
        return motion[:-1], (1 if motion[-1] == "+" else -1)
    return None


def bindings_from_control(control):
    """Every (input_id, action) pair currently configured, in a stable order."""
    pairs = []
    for motion in MOTION:
        for axis in control.get("axes", {}).get(motion, []):
            pairs.append((input_id("axis", axis), motion))
    for key, moves in control.get("keys", {}).items():
        for motion, sign in moves.items():
            pairs.append((input_id("key", key), f"{motion}{'+' if sign > 0 else '-'}"))
    for action, names in control.get("buttons", {}).items():
        for name in names:
            pairs.append((input_id("button", name), action))
    for key, actions in control.get("hotkeys", {}).items():
        for action in ([actions] if isinstance(actions, str) else actions):
            pairs.append((input_id("key", key), action))
    return pairs


def find_conflicts(control):
    """R9: inputs bound to more than one action -> {input_id: [action, ...]}."""
    by_input = {}
    for inp, action in bindings_from_control(control):
        by_input.setdefault(inp, []).append(action)
    return {inp: sorted(actions) for inp, actions in by_input.items() if len(actions) > 1}


def add_binding(control, inp, action):
    """Add a binding to the control dict in place. Existing bindings are never silently
    replaced: a second action on the same input is kept, so find_conflicts can warn about it."""
    if action not in ACTION_LABELS:
        raise ValueError(f"unknown action {action!r}")
    if (inp, action) in bindings_from_control(control):
        return False
    kind, name = parse_input(inp)
    if kind == "axis":
        if action not in MOTION:
            raise ValueError("an axis can only drive a motion action (surge, sway, heave, yaw)")
        control.setdefault("axes", {}).setdefault(action, []).append(name)
    elif kind == "key" and _motion_key_action(action):
        motion, sign = _motion_key_action(action)
        control.setdefault("keys", {}).setdefault(name, {})[motion] = sign
    elif kind == "key":
        hot = control.setdefault("hotkeys", {})
        current = hot.get(name, [])
        current = [current] if isinstance(current, str) else list(current)
        hot[name] = current + [action]
    elif kind == "button":
        if _motion_key_action(action) or action in MOTION:
            raise ValueError("a button can only trigger a command, not a motion action")
        control.setdefault("buttons", {}).setdefault(action, []).append(name)
    return True


def remove_binding(control, inp, action):
    kind, name = parse_input(inp)
    removed = False
    if kind == "axis" and name in control.get("axes", {}).get(action, []):
        control["axes"][action].remove(name)
        removed = True
    elif kind == "key" and _motion_key_action(action):
        motion, _ = _motion_key_action(action)
        moves = control.get("keys", {}).get(name, {})
        if motion in moves:
            del moves[motion]
            removed = True
            if not moves:
                del control["keys"][name]
    elif kind == "key" and name in control.get("hotkeys", {}):
        current = control["hotkeys"][name]
        current = [current] if isinstance(current, str) else list(current)
        if action in current:
            current.remove(action)
            removed = True
            if current:
                control["hotkeys"][name] = current
            else:
                del control["hotkeys"][name]
    elif kind == "button" and name in control.get("buttons", {}).get(action, []):
        control["buttons"][action].remove(name)
        removed = True
    return removed


class LearnDetector:
    """R7 'press the input you want to bind'. Feed it the sampler's states and key events.

    The first state is used as a baseline (sticks may rest off-centre), so only movements
    AFTER learn mode started can be detected."""

    def __init__(self, axis_threshold=AXIS_THRESHOLD):
        self.threshold = axis_threshold
        self._baseline = False
        self._buttons = {}
        self._axes = {}

    def feed_state(self, state):
        axes = state.get("axes", {})
        buttons = state.get("buttons", {})
        if not self._baseline:
            self._baseline = True
            self._buttons, self._axes = dict(buttons), dict(axes)
            return None
        found = None
        for name, pressed in buttons.items():
            if pressed and not self._buttons.get(name, False) and found is None:
                found = input_id("button", name)
        for name, value in axes.items():
            before = self._axes.get(name, 0.0)
            crossed = (value >= self.threshold and before < self.threshold) or \
                      (value <= -self.threshold and before > -self.threshold)
            if crossed and found is None:
                found = input_id("axis", name)
        self._buttons, self._axes = dict(buttons), dict(axes)
        return found

    @staticmethod
    def feed_key(key):
        return input_id("key", key)


def control_for_mapper(control):
    """A deep copy that is safe to hand to other threads."""
    return copy.deepcopy(control)
