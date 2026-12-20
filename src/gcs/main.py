"""Headless entry point (no window): python -m gcs.main
The GUI is started with: python -m gcs.gui
"""
import logging
import queue
import time

from gcs.config.loader import load_config
from gcs.logging_setup import setup_logging
from gcs.services import Services


def print_notifications(bus):
    """Operator messages for the console. The GUI shows the same events in its panels."""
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
    bus.subscribe("mnflty.state", lambda d: print(
        f"[MNFLTY] {d['state']}" + ("" if d["mcu_ok"] is None else
                                    " (microcontroller OK)" if d["mcu_ok"] else
                                    " (MICROCONTROLLER NOT CONNECTED)")))
    bus.subscribe("payload.result", lambda d: print(
        f"[PAYLOAD] {_describe(d['request'])}: "
        f"{'OK' if d['ok'] else 'FAILED - ' + str(d['error'])}"))
    bus.subscribe("video.camera_state", lambda d: print(
        f"[VIDEO] camera {d['camera']} {'ONLINE' if d['online'] else 'OFFLINE'}"))


def main():
    cfg = load_config("config/config.json")
    setup_logging(**cfg["logging"])
    log = logging.getLogger("gcs.main")
    services = Services(cfg)
    print_notifications(services.bus)
    motion_q = services.bus.subscribe_queue("vehicle.motion", maxsize=1)
    telemetry_q = services.bus.subscribe_queue("vehicle.telemetry", maxsize=1)
    video_q = services.bus.subscribe_queue("video.stats", maxsize=1)
    services.start()
    log.info("GCS running (headless). F1 arm, F2 disarm, F3 MANUAL, F4 STABILIZE, F8 admin "
             "status; G/H gripper A close/open, J/K pump A on/off, X stop all payloads.")
    cams = ""
    try:
        while services.sampler.is_alive():
            time.sleep(1.0)
            try:
                cams = _cams_text(video_q.get_nowait())
            except queue.Empty:
                pass
            try:
                tel, motion = telemetry_q.get_nowait(), motion_q.get_nowait()
            except queue.Empty:
                continue
            depth = "--" if tel["depth_m"] is None else f"{tel['depth_m']:.2f}m"
            print(f"link={'OK' if tel['connected'] else 'NO'} armed={tel['armed']} "
                  f"mode={tel['mode']} depth={depth} failsafe={tel['failsafe'] or '-'} | "
                  f"surge={motion['surge']} sway={motion['sway']} "
                  f"heave={motion['heave']} yaw={motion['yaw']} | cams: {cams or '-'}")
    except KeyboardInterrupt:
        pass
    finally:
        alive = services.stop()
        if alive:
            print(f"WARNING: threads still running: {alive}")


def _describe(request):
    if request.get("type") in ("stop_all", "status"):
        return request["type"]
    return f"{request.get('payload')} {request.get('action')}"


def _cams_text(stats):
    parts = []
    for cam, s in sorted(stats["cameras"].items()):
        lat = "" if s["latency_ms"] is None else f" {s['latency_ms']}ms"
        parts.append(f"{cam}:{s['fps']:.0f}fps{lat}" if s["online"] else f"{cam}:OFFLINE")
    return " ".join(parts)


if __name__ == "__main__":
    main()
