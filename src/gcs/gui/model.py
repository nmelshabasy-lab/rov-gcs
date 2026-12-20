"""Dashboard state (R12, R11): everything the GUI shows, as plain Python. No Qt here.

The GUI thread feeds bus messages into DashboardModel.apply() and then reads its fields.
Because it has no Qt or threads, it is unit-tested directly.
"""
import logging
import queue
from collections import deque
from types import MappingProxyType

CAMERA_STALE_S = 1.5       # no frame for this long -> "Camera Offline" placeholder
BATTERY_LOW_PCT = 20


class DashboardModel:
    def __init__(self, camera_slots=(0, 1, 2, 3)):
        self.camera_slots = tuple(camera_slots)
        self.controller = None
        self.mavlink_connected = None          # None = not known yet
        self.mnflty = {"state": "unknown", "mcu_ok": None, "detail": ""}
        self.admin = {"ok": None, "detail": ""}
        self.vehicle = {"armed": None, "mode": "-", "depth_m": None, "failsafe": [],
                        "roll_deg": None, "pitch_deg": None, "yaw_deg": None,
                        "battery_v": None, "battery_pct": None}
        self.payload = {"grippers_deg": [None, None], "pumps": [None, None],
                        "watchdog": False, "last_seen": None}
        self.cameras = {c: {"online": False, "fps": 0.0, "latency_ms": None,
                            "frame": None, "last_frame": None} for c in self.camera_slots}
        self.last_result = "-"

    # ------------------------------------------------------------------ bus -> model
    def apply(self, topic, data, now):
        if topic == "input.controller.connected":
            self.controller = data["name"]
        elif topic == "input.controller.disconnected":
            self.controller = None
        elif topic == "vehicle.link":
            self.mavlink_connected = bool(data["connected"])
        elif topic == "vehicle.telemetry":
            for key in self.vehicle:
                if key in data:
                    self.vehicle[key] = data[key]
            self.vehicle["failsafe"] = list(data.get("failsafe", []))
        elif topic == "vehicle.failsafe":
            self.vehicle["failsafe"] = list(data["reasons"]) if data["active"] else []
        elif topic == "vehicle.command_result":
            self.last_result = f"{data['command']}: {'OK' if data['ok'] else 'FAILED'}" \
                               f" ({data['detail']})"
        elif topic == "mnflty.state":
            self.mnflty = {"state": data["state"], "mcu_ok": data["mcu_ok"],
                           "detail": data.get("detail", "")}
        elif topic == "payload.status":
            self.payload.update(grippers_deg=list(data["grippers_deg"]),
                                pumps=list(data["pumps"]), watchdog=bool(data["watchdog"]),
                                last_seen=now)
        elif topic == "payload.result":
            req = data["request"]
            if req.get("type") == "status" and data["ok"]:
                return                      # routine poll: do not hide the operator's last action
            name = req.get("type") or f"{req.get('payload')} {req.get('action')}"
            self.last_result = f"{name}: {'OK' if data['ok'] else 'FAILED - ' + str(data['error'])}"
        elif topic == "video.frame":
            cam = self.cameras.get(data["camera"])
            if cam is not None:
                cam.update(frame=data["frame"], last_frame=now, online=True,
                           fps=data["fps"], latency_ms=data["latency_ms"])
        elif topic == "video.camera_state":
            cam = self.cameras.get(data["camera"])
            if cam is not None:
                cam["online"] = bool(data["online"])
        elif topic == "video.stats":
            for c, s in data["cameras"].items():
                cam = self.cameras.get(c)
                if cam is not None:
                    cam["fps"] = s["fps"]
                    cam["latency_ms"] = s["latency_ms"]
        elif topic == "admin.response":
            self.admin = {"ok": bool(data.get("ok")),
                          "detail": str(data.get("result", data.get("error", "")))}

    # ------------------------------------------------------------------ model -> view
    def camera_view(self, cam_id, now):
        """('live', frame) or ('offline', reason). Stale frames never count as live."""
        cam = self.cameras.get(cam_id)
        if cam is None:
            return "offline", "not configured"
        if not cam["online"] or cam["last_frame"] is None:
            return "offline", "no signal"
        if now - cam["last_frame"] > CAMERA_STALE_S:
            return "offline", "frames stopped"
        return "live", cam["frame"]

    def alerts(self, now):
        """[(level, text)] for everything that needs the operator's attention (R12)."""
        out = []
        if self.mavlink_connected is False:
            out.append(("error", "Vehicle link lost"))
        elif self.mavlink_connected is None:
            out.append(("warning", "Waiting for vehicle heartbeat"))
        for reason in self.vehicle["failsafe"]:
            out.append(("error", f"Failsafe active: {reason} (neutral sent)"))
        if self.mnflty["state"] != "connected":
            out.append(("error", "Payload bridge not connected"))
        elif self.mnflty["mcu_ok"] is False:
            out.append(("error", "Payload microcontroller not connected"))
        if self.payload["watchdog"]:
            out.append(("warning", "Payload microcontroller in safe mode (pumps off)"))
        for cam_id in self.camera_slots:
            state, reason = self.camera_view(cam_id, now)
            if state == "offline":
                out.append(("warning", f"Camera {cam_id} offline ({reason})"))
        if self.admin["ok"] is False:
            out.append(("warning", f"Admin server: {self.admin['detail']}"))
        pct = self.vehicle["battery_pct"]
        if pct is not None and pct < BATTERY_LOW_PCT:
            out.append(("warning", f"Battery low ({pct}%)"))
        return out


class LogBuffer:
    """Keeps recent log records for the log panel, with a severity filter (R12)."""

    LEVELS = MappingProxyType({"debug": logging.DEBUG, "info": logging.INFO,
                               "warning": logging.WARNING, "error": logging.ERROR})

    def __init__(self, maxlen=2000):
        self._records = deque(maxlen=maxlen)

    def add(self, levelno, text):
        self._records.append((levelno, text))

    def lines(self, min_level="debug"):
        floor = self.LEVELS[min_level]
        return [text for levelno, text in self._records if levelno >= floor]


class GuiLogHandler(logging.Handler):
    """Sends log records from ANY thread to the GUI thread through a bounded queue (R13)."""

    def __init__(self, maxsize=2000):
        super().__init__()
        self.records = queue.Queue(maxsize=maxsize)

    def emit(self, record):
        try:
            self.records.put_nowait((record.levelno, self.format(record)))
        except queue.Full:
            pass   # the GUI is behind; the file log still has everything
