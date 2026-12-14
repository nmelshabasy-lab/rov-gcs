"""Admin client (inside the GCS): talks to the bottomside admin server.

Bus: subscribes admin.request {"cmd": "...", "args": {...}}
     publishes  admin.response {"request": {...}, "ok": bool, "result"/"error": ...}
"""
import json
import logging
import queue
import socket
import threading

log = logging.getLogger(__name__)


class AdminClient:
    def __init__(self, host, port, token, timeout=3.0):
        self.host, self.port, self.token, self.timeout = host, port, token, timeout

    def request(self, cmd, **args):
        payload = {"token": self.token, "cmd": cmd, **args}
        try:
            with socket.create_connection((self.host, self.port), self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(json.dumps(payload).encode() + b"\n")
                line = sock.makefile("rb").readline()
            return json.loads(line)
        except (OSError, ValueError) as exc:
            return {"ok": False, "error": f"admin link failed: {exc}"}


class AdminService(threading.Thread):
    """Bus wrapper so the GUI never blocks on the network."""

    def __init__(self, bus, admin_cfg):
        super().__init__(name="admin-client", daemon=True)
        self.bus = bus
        self.client = AdminClient(admin_cfg["host"], admin_cfg["port"], admin_cfg["token"])
        self._requests = bus.subscribe_queue("admin.request", maxsize=10)
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()

    def run(self):
        while not self._stop_event.is_set():
            try:
                req = self._requests.get(timeout=0.2)
            except queue.Empty:
                continue
            resp = self.client.request(req["cmd"], **req.get("args", {}))
            resp["request"] = req
            log.info("Admin %s -> %s", req["cmd"], "OK" if resp.get("ok") else resp.get("error"))
            self.bus.publish("admin.response", resp)
