"""Decides whether the vehicle should be held at neutral (R24)."""


class Failsafe:
    def __init__(self, input_timeout=1.0, link_timeout=3.0):
        self.input_timeout = input_timeout
        self.link_timeout = link_timeout

    def evaluate(self, now, last_input, last_heartbeat, controller_lost):
        """Return the set of active failsafe reasons (empty set = all fine).

        last_heartbeat is None until the first heartbeat was ever seen (then we are simply
        waiting for the vehicle, which is not a failsafe)."""
        reasons = set()
        if now - last_input > self.input_timeout:
            reasons.add("input_timeout")
        if last_heartbeat is not None and now - last_heartbeat > self.link_timeout:
            reasons.add("link_lost")
        if controller_lost:
            reasons.add("controller_lost")
        return reasons
