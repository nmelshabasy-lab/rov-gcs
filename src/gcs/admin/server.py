"""Bottomside admin server (runs on the ROV computer, NOT in the GCS).

Protocol: one JSON object per line over TCP, on its own port (separate from MAVLink).
  request : {"token": "...", "cmd": "status|power_off|reboot|restart_service", "service": "..."}
  response: {"ok": true, "result": ...}  or  {"ok": false, "error": "..."}

Safe by default: it only PRETENDS to run power/reboot/restart (dry-run) unless started
with --live. Only whitelisted services can be restarted.

Run:  python -m gcs.admin.server            (dry-run, safe on your laptop)
      python -m gcs.admin.server --live     (on the real bottomside computer)
"""
import argparse
import hmac
import json
import logging
import os
import platform
import socket
import socketserver
import subprocess
import threading

log = logging.getLogger("gcs.admin.server")

COMMANDS = ("status", "power_off", "reboot", "restart_service")


class AdminServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, token, services, dry_run=True):
        super().__init__(address, AdminHandler)
        self.token = token
        self.services = list(services)
        self.dry_run = dry_run

    # returns (response_dict, action_or_None); action runs AFTER the reply is sent
    def dispatch(self, req):
        if not hmac.compare_digest(str(req.get("token", "")), self.token):
            return {"ok": False, "error": "bad token"}, None
        cmd = req.get("cmd")
        if cmd == "status":
            return {"ok": True, "result": self._status()}, None
        if cmd in ("power_off", "reboot"):
            argv = ["systemctl", "poweroff" if cmd == "power_off" else "reboot"]
            return self._plan(cmd, argv, deferred=True)
        if cmd == "restart_service":
            service = req.get("service")
            if service not in self.services:
                return {"ok": False, "error": f"service {service!r} is not whitelisted"}, None
            return self._plan(f"restart {service}", ["systemctl", "restart", service])
        return {"ok": False, "error": f"unknown command {cmd!r}"}, None

    def _plan(self, label, argv, deferred=False):
        if self.dry_run:
            log.warning("DRY-RUN: would run %s", argv)
            return {"ok": True, "result": f"dry-run: would {label}"}, None
        if deferred:
            return {"ok": True, "result": f"{label} requested"}, lambda: self._run(argv)
        proc = self._run(argv)
        ok = proc is not None and proc.returncode == 0
        return {"ok": ok, "result": f"{label}: exit {getattr(proc, 'returncode', '?')}"}, None

    @staticmethod
    def _run(argv):
        log.warning("Running %s", argv)
        try:
            return subprocess.run(argv, check=False, timeout=30, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            log.exception("Command failed: %s", argv)
            return None

    def _service_state(self, name):
        if self.dry_run:
            return "unknown (dry-run)"
        proc = self._run(["systemctl", "is-active", name])
        return proc.stdout.decode().strip() if proc else "unknown"

    def _status(self):
        uptime = None
        if os.path.exists("/proc/uptime"):
            with open("/proc/uptime", encoding="utf-8") as f:
                uptime = float(f.read().split()[0])
        load = os.getloadavg() if hasattr(os, "getloadavg") else None
        return {
            "host": socket.gethostname(),
            "platform": platform.platform(),
            "uptime_s": uptime,
            "load": load,
            "dry_run": self.dry_run,
            "services": {s: self._service_state(s) for s in self.services},
        }


class AdminHandler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            req = json.loads(self.rfile.readline(65536))
            if not isinstance(req, dict):
                raise TypeError("request must be an object")
        except (ValueError, TypeError, OSError):
            resp, action = {"ok": False, "error": "invalid request"}, None
        else:
            resp, action = self.server.dispatch(req)
        try:
            self.wfile.write(json.dumps(resp).encode() + b"\n")
            self.wfile.flush()
        except OSError:
            return
        if action:
            action()


def main():
    parser = argparse.ArgumentParser(description="ROV bottomside admin server")
    parser.add_argument("--config", default="config/config.json")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--live", action="store_true", help="really run power/reboot/restart")
    args = parser.parse_args()

    from gcs.config.loader import load_config
    cfg = load_config(args.config)["admin"]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    server = AdminServer((args.host or cfg["host"], args.port or cfg["port"]),
                         cfg["token"], cfg["services"], dry_run=not args.live)
    log.info("Admin server on %s:%s (%s), services=%s", *server.server_address,
             "LIVE" if args.live else "dry-run", server.services)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    threading.current_thread().name = "admin-server"
    main()
