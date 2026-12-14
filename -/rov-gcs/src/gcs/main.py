"""Entry point: python -m gcs.main"""
import logging
import queue
import time

from gcs.bus.event_bus import EventBus
from gcs.input.profiles import ProfileManager
from gcs.input.sampler import InputSampler
from gcs.logging_setup import setup_logging

from gcs.admin.client import AdminService
from gcs.config.loader import load_config
from gcs.vehicle.actions import ActionMapper
from gcs.vehicle.mavlink_link import MavlinkLink


def main():
    cfg = load_config("config/config.json")
    setup_logging(**cfg["logging"])
    log = logging.getLogger("gcs.main")

    bus = EventBus()
    profiles = ProfileManager(cfg["profiles_file"], cfg["input"]["default_profile"])
    ActionMapper(bus, cfg["control"])  # input -> vehicle.motion / vehicle.command

    # Operator notifications. The Phase 4 GUI will subscribe to the same topics.
    bus.subscribe("input.controller.connected", lambda d: print(f"[+] Controller: {d['name']}"))
    bus.subscribe("input.controller.disconnected", lambda d: print(f"[-] Lost: {d['name']}"))
    bus.subscribe("vehicle.link", lambda d: print(
        "[VEHICLE] heartbeat OK" if d["connected"] else "[VEHICLE] HEARTBEAT LOST"))
    bus.subscribe("vehicle.failsafe", lambda d: print(
        f"[FAILSAFE] ACTIVE {d['reasons']} - sending neutral" if d["active"]
        else "[FAILSAFE] cleared"))
    bus.subscribe("vehicle.command_result", lambda d: print(
        f"[CMD] {d['command']}: {'OK' if d['ok'] else 'FAILED'} - {d['detail']}"))
    bus.subscribe("admin.response", lambda d: print(
        f"[ADMIN] {d['request']['cmd']}: {d.get('result', d.get('error'))}"))

    motion_q = bus.subscribe_queue("vehicle.motion", maxsize=1)    # thread-safe hand-off
    telemetry_q = bus.subscribe_queue("vehicle.telemetry", maxsize=1)

    sampler = InputSampler(bus, cfg["input"], profiles)
    link = MavlinkLink(bus, cfg["vehicle"])
    admin = AdminService(bus, cfg["admin"])
    threads = [sampler, link, admin]
    for t in threads:
        t.start()
    log.info("GCS running. F1 arm, F2 disarm, F3 MANUAL, F4 STABILIZE, F8 admin status. Ctrl+C quits.")

    try:
        while sampler.is_alive():
            time.sleep(1.0)  # print once a second, not at 50 Hz
            try:
                tel, motion = telemetry_q.get_nowait(), motion_q.get_nowait()
            except queue.Empty:
                continue
            depth = "--" if tel["depth_m"] is None else f"{tel['depth_m']:.2f}m"
            print(f"link={'OK' if tel['connected'] else 'NO'} armed={tel['armed']} "
                  f"mode={tel['mode']} depth={depth} failsafe={tel['failsafe'] or '-'} | "
                  f"surge={motion['surge']} sway={motion['sway']} "
                  f"heave={motion['heave']} yaw={motion['yaw']}")
    except KeyboardInterrupt:
        pass
    finally:
        for t in threads:
            t.stop()
        for t in threads:
            t.join(timeout=2)


if __name__ == "__main__":
    main()
