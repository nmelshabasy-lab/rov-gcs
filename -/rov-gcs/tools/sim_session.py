"""Headless end-to-end check: fake input -> GCS vehicle code -> fake vehicle.
Needs tools/fake_vehicle.py running in another terminal.  python tools/sim_session.py
"""
import threading
import time

from gcs.bus.event_bus import EventBus

from gcs.config.loader import load_config
from gcs.vehicle.actions import ActionMapper
from gcs.vehicle.mavlink_link import MavlinkLink


def main():
    cfg = load_config("config/config.json")
    bus = EventBus()
    ActionMapper(bus, cfg["control"])
    for topic in ("vehicle.link", "vehicle.failsafe", "vehicle.command_result"):
        bus.subscribe(topic, lambda d, t=topic: print(f"  <{t}> {d}"))
    tel_q = bus.subscribe_queue("vehicle.telemetry", maxsize=1)
    link = MavlinkLink(bus, cfg["vehicle"])
    link.start()

    stop = threading.Event()
    state = {"axes": {}, "buttons": {}, "keys": []}

    def feeder():  # pretend to be the input sampler at 50 Hz
        while not stop.is_set():
            bus.publish("input.state", dict(state))
            time.sleep(0.02)

    threading.Thread(target=feeder, daemon=True).start()

    def show(label):
        time.sleep(1.2)
        print(f"{label}: {tel_q.get()}")

    show("start")
    print("-> arm (F1)")
    bus.publish("input.key", {"key": "f1", "down": True})
    show("after arm")
    print("-> mode STABILIZE (F4)")
    bus.publish("input.key", {"key": "f4", "down": True})
    show("after mode")
    print("-> heave down = dive (right stick)")
    state["axes"] = {"right_stick_y": -1.0}
    time.sleep(1.5)
    state["axes"] = {}
    print("-> input stops (feeder stopped) => failsafe expected")
    stop.set()
    time.sleep(2.5)
    show("failsafe")
    link.stop()


if __name__ == "__main__":
    main()
