"""MAVLink link to the vehicle (via MAVProxy's network output).

One thread owns the connection (pymavlink is not thread-safe) and does everything: reads
messages, sends commands, streams MANUAL_CONTROL at a steady rate, runs the failsafe.

Subscribes (queues): vehicle.motion, vehicle.command, input.controller.connected and
input.controller.disconnected.

Publishes:

* ``vehicle.link``: {"connected": bool}
* ``vehicle.telemetry``: connected, armed, mode, depth, attitude, battery, failsafe
* ``vehicle.command_result``: {"command", "ok", "detail"}
* ``vehicle.failsafe``: {"active": bool, "reasons": [...]}
"""
import logging
import math
import queue
import threading
import time

from .failsafe import Failsafe

log = logging.getLogger(__name__)

NEUTRAL = {"surge": 0.0, "sway": 0.0, "heave": 0.0, "yaw": 0.0}


def motion_to_manual_control(motion):
    """-1..1 floats -> MANUAL_CONTROL ints. x/y/r: -1000..1000, z: 0..1000 (500 = neutral)."""
    def c(v, lo, hi):
        return int(max(lo, min(hi, v)))

    x = c(motion["surge"] * 1000, -1000, 1000)
    y = c(motion["sway"] * 1000, -1000, 1000)
    z = c(500 + motion["heave"] * 500, 0, 1000)
    r = c(motion["yaw"] * 1000, -1000, 1000)
    return x, y, z, r


class MavlinkLink(threading.Thread):
    def __init__(self, bus, vehicle_cfg):
        super().__init__(name="mavlink", daemon=True)
        self.bus = bus
        self.conn_str = vehicle_cfg["connection"]
        self.control_period = 1.0 / float(vehicle_cfg["control_rate_hz"])
        self.telemetry_period = 1.0 / float(vehicle_cfg["telemetry_rate_hz"])
        self.link_timeout = float(vehicle_cfg["link_timeout_s"])
        self.command_timeout = float(vehicle_cfg["command_timeout_s"])
        self.failsafe = Failsafe(float(vehicle_cfg["input_timeout_s"]), self.link_timeout)

        self._stop_event = threading.Event()
        self._motion_q = bus.subscribe_queue("vehicle.motion", maxsize=1)
        self._cmd_q = bus.subscribe_queue("vehicle.command", maxsize=20)
        self._ctrl_lost_q = bus.subscribe_queue("input.controller.disconnected", maxsize=5)
        self._ctrl_back_q = bus.subscribe_queue("input.controller.connected", maxsize=5)

        # state below is only touched by this thread
        self.master = None
        self.motion = dict(NEUTRAL)
        self.last_input = time.monotonic()
        self.last_heartbeat = None
        self.link_ok = False
        self.armed = False
        self.custom_mode = None
        self.mode_name = "UNKNOWN"
        self.depth_m = None
        self.attitude = {"roll_deg": None, "pitch_deg": None, "yaw_deg": None}
        self.battery = {"battery_v": None, "battery_pct": None}
        self.controller_lost = False
        self.active_failsafe = set()
        self.pending = None

    def stop(self):
        self._stop_event.set()

    # ------------------------------------------------------------------ main loop
    def run(self):
        self._connect()
        if self.master is None:
            return
        now = time.monotonic()
        next_ctrl = next_hb = next_tel = now
        log.info("MAVLink link started (%s)", self.conn_str)
        while not self._stop_event.is_set():
            self._read_messages()
            self._read_inputs()
            self._drain_commands()
            now = time.monotonic()
            self._update_failsafe(now)
            self._check_pending(now)
            if now >= next_hb:
                self._guard(self._send_gcs_heartbeat)
                next_hb = now + 1.0
            if now >= next_ctrl:
                self._guard(self._send_control)
                next_ctrl = now + self.control_period
            if now >= next_tel:
                self._publish_telemetry()
                next_tel = now + self.telemetry_period
            time.sleep(0.005)
        self._close_connection()
        log.info("MAVLink link stopped")

    def _close_connection(self):
        """R16: the UDP socket must be closed, not just abandoned."""
        if self.master is not None:
            try:
                self.master.close()
            except OSError:
                pass
            self.master = None

    @staticmethod
    def _guard(send):
        """Run a send; a network hiccup must never kill the link thread."""
        try:
            send()
        except OSError as exc:
            log.debug("MAVLink send failed: %s", exc)

    def _connect(self):
        from pymavlink import mavutil  # imported here so unit tests don't need it
        self.mavutil = mavutil
        while not self._stop_event.is_set():
            try:
                self.master = mavutil.mavlink_connection(self.conn_str)
                return
            except Exception as exc:  # noqa: BLE001 - network/serial errors vary
                log.error("MAVLink connect failed (%s): %s; retrying", self.conn_str, exc)
                self._stop_event.wait(2.0)

    # ------------------------------------------------------------------ receiving
    def _read_messages(self):
        while True:
            try:
                msg = self.master.recv_match(blocking=False)
            except OSError:
                # Windows reports "port unreachable" (vehicle gone) as an error on the next
                # read of a UDP socket. That is not fatal: treat it as "no message".
                return
            if msg is None:
                return
            kind = msg.get_type()
            if kind == "HEARTBEAT":
                self._on_heartbeat(msg)
            elif kind == "COMMAND_ACK":
                self._on_ack(msg)
            elif kind == "VFR_HUD":
                self.depth_m = round(-float(msg.alt), 2)
            elif kind == "ATTITUDE":
                self.attitude = {"roll_deg": round(math.degrees(msg.roll), 1),
                                 "pitch_deg": round(math.degrees(msg.pitch), 1),
                                 "yaw_deg": round(math.degrees(msg.yaw) % 360, 1)}
            elif kind == "SYS_STATUS":
                self.battery = {"battery_v": round(msg.voltage_battery / 1000.0, 2),
                                "battery_pct": msg.battery_remaining if msg.battery_remaining >= 0
                                else None}

    def _on_heartbeat(self, msg):
        mavlink = self.mavutil.mavlink
        if msg.type == mavlink.MAV_TYPE_GCS or msg.autopilot == mavlink.MAV_AUTOPILOT_INVALID:
            return  # ignore other ground stations / non-autopilot components
        self.master.target_system = msg.get_srcSystem()
        self.master.target_component = msg.get_srcComponent()
        self.last_heartbeat = time.monotonic()
        self.armed = bool(msg.base_mode & mavlink.MAV_MODE_FLAG_SAFETY_ARMED)
        self.custom_mode = msg.custom_mode
        names = {v: k for k, v in (self.master.mode_mapping() or {}).items()}
        self.mode_name = names.get(msg.custom_mode, f"MODE_{msg.custom_mode}")
        if not self.link_ok:
            self.link_ok = True
            log.warning("Vehicle heartbeat received (system %s)", self.master.target_system)
            self.bus.publish("vehicle.link", {"connected": True})

    def _on_ack(self, msg):
        if self.pending and self.pending.get("cmd_id") == msg.command:
            ok = msg.result == self.mavutil.mavlink.MAV_RESULT_ACCEPTED
            detail = "ACK accepted" if ok else f"ACK rejected (result {msg.result})"
            self._finish_pending(ok, detail)

    # ------------------------------------------------------------------ inputs
    def _read_inputs(self):
        try:
            while True:
                self.motion = self._motion_q.get_nowait()
                self.last_input = time.monotonic()
        except queue.Empty:
            pass
        try:
            while True:
                self._ctrl_lost_q.get_nowait()
                self.controller_lost = True
        except queue.Empty:
            pass
        try:
            while True:
                self._ctrl_back_q.get_nowait()
                self.controller_lost = False
        except queue.Empty:
            pass

    # ------------------------------------------------------------------ commands (R21)
    def _drain_commands(self):
        if self.pending is not None:
            return  # one command at a time
        try:
            cmd = self._cmd_q.get_nowait()
        except queue.Empty:
            return
        self._start_command(cmd)

    def _start_command(self, cmd):
        kind = cmd.get("type")
        name = kind if kind != "mode" else f"mode {cmd.get('mode')}"
        if not self.link_ok:
            self._publish_result(name, False, "no vehicle link")
            return
        deadline = time.monotonic() + self.command_timeout
        mavlink = self.mavutil.mavlink
        if kind in ("arm", "disarm"):
            self.master.mav.command_long_send(
                self.master.target_system, self.master.target_component,
                mavlink.MAV_CMD_COMPONENT_ARM_DISARM, 0,
                1 if kind == "arm" else 0, 0, 0, 0, 0, 0, 0)
            self.pending = {"name": name, "cmd_id": mavlink.MAV_CMD_COMPONENT_ARM_DISARM,
                            "deadline": deadline}
        elif kind == "mode":
            mapping = self.master.mode_mapping() or {}
            mode_id = mapping.get(cmd.get("mode"))
            if mode_id is None:
                self._publish_result(name, False, "unknown mode for this vehicle")
                return
            self.master.set_mode(mode_id)
            self.pending = {"name": name, "mode_id": mode_id, "deadline": deadline}
        else:
            self._publish_result(name, False, "unknown command")

    def _check_pending(self, now):
        p = self.pending
        if p is None:
            return
        if "mode_id" in p and self.custom_mode == p["mode_id"]:
            self._finish_pending(True, "heartbeat shows new mode")
        elif now > p["deadline"]:
            self._finish_pending(False, "no confirmation from vehicle (timeout)")

    def _finish_pending(self, ok, detail):
        name = self.pending["name"]
        self.pending = None
        self._publish_result(name, ok, detail)

    def _publish_result(self, name, ok, detail):
        log.info("Command %s -> %s (%s)", name, "OK" if ok else "FAILED", detail)
        self.bus.publish("vehicle.command_result", {"command": name, "ok": ok, "detail": detail})

    # ------------------------------------------------------------------ control + failsafe
    def _update_failsafe(self, now):
        if self.link_ok and now - self.last_heartbeat > self.link_timeout:
            self.link_ok = False
            log.error("Vehicle heartbeat lost")
            self.bus.publish("vehicle.link", {"connected": False})
        reasons = self.failsafe.evaluate(now, self.last_input, self.last_heartbeat,
                                         self.controller_lost)
        if reasons != self.active_failsafe:
            self.active_failsafe = reasons
            log.warning("Failsafe %s: %s", "ACTIVE" if reasons else "cleared", sorted(reasons))
            self.bus.publish("vehicle.failsafe",
                             {"active": bool(reasons), "reasons": sorted(reasons)})

    def _send_control(self):
        if self.last_heartbeat is None:
            return  # never saw the vehicle; nobody to send to
        motion = NEUTRAL if self.active_failsafe else self.motion
        x, y, z, r = motion_to_manual_control(motion)
        self.master.mav.manual_control_send(self.master.target_system, x, y, z, r, 0)

    def _send_gcs_heartbeat(self):
        mavlink = self.mavutil.mavlink
        self.master.mav.heartbeat_send(mavlink.MAV_TYPE_GCS, mavlink.MAV_AUTOPILOT_INVALID,
                                       0, 0, mavlink.MAV_STATE_ACTIVE)

    def _publish_telemetry(self):
        self.bus.publish("vehicle.telemetry", {
            "connected": self.link_ok,
            "armed": self.armed,
            "mode": self.mode_name,
            "depth_m": self.depth_m,
            "failsafe": sorted(self.active_failsafe),
            **self.attitude,
            **self.battery,
        })
