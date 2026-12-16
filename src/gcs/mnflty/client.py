"""GCS-side MNFLTY client: talks to the bridge, publishes results on the bus.

Subscribes (queue): payload.command
    {"payload": "gripper_a", "action": "close", "param": 0}     (type defaults to "action")
    {"type": "stop_all"}   {"type": "status"}
Publishes:
    mnflty.state    {"state": "connecting|connected|disconnected", "mcu_ok": bool|None,
                     "detail": str, "retry_in": float|None}
    payload.result  {"request": {...}, "ok": bool, "error": str|None}
    payload.status  {"grippers_deg": [a, b], "pumps": [a, b], "watchdog": bool}
"""
import logging
import queue
import socket
import threading
import time

from . import protocol as p

log = logging.getLogger(__name__)


class MnfltyClient(threading.Thread):
    def __init__(self, bus, cfg):
        super().__init__(name="mnflty-client", daemon=True)
        self.bus = bus
        self.host, self.port = cfg["host"], int(cfg["port"])
        self.heartbeat_s = float(cfg["heartbeat_s"])
        self.timeout_s = float(cfg["timeout_s"])
        self.backoff_min = float(cfg["backoff_min_s"])
        self.backoff_max = float(cfg["backoff_max_s"])
        self._cmd_q = bus.subscribe_queue("payload.command", maxsize=50)
        self._stop_event = threading.Event()
        self._seq = 0
        self._published = None
        self._mcu_ok = None

    def stop(self):
        self._stop_event.set()

    # ------------------------------------------------------------------ main loop
    def run(self):
        backoff = self.backoff_min
        while not self._stop_event.is_set():
            self._set_state("connecting", detail=f"{self.host}:{self.port}")
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.timeout_s)
            except OSError as exc:
                self._set_state("disconnected", detail=str(exc), retry_in=backoff)
                self._wait_failing_commands(backoff)
                backoff = min(backoff * 2, self.backoff_max)
                continue
            backoff = self.backoff_min
            reason = self._session(sock)
            self._mcu_ok = None
            self._set_state("disconnected", detail=reason, retry_in=self.backoff_min)
            self._wait_failing_commands(self.backoff_min)

    def _wait_failing_commands(self, seconds):
        """Sleep, but answer commands right away with 'not connected'."""
        end = time.monotonic() + seconds
        while time.monotonic() < end and not self._stop_event.is_set():
            self._drain_commands(None, {})
            self._stop_event.wait(0.05)

    def _session(self, sock):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(0.05)
        parser = p.FrameParser()
        pending = {}               # seq -> (request, type, deadline)
        hb_seq = None
        hb_deadline = 0.0
        next_hb = 0.0
        self._set_state("connected", detail=f"{self.host}:{self.port}")
        reason = "closed"
        try:
            while not self._stop_event.is_set():
                now = time.monotonic()
                if now >= next_hb and hb_seq is None:
                    hb_seq = self._next_seq()
                    sock.sendall(p.encode(p.T_HEARTBEAT, hb_seq))
                    hb_deadline = now + self.timeout_s
                    next_hb = now + self.heartbeat_s
                self._drain_commands(sock, pending)
                try:
                    data = sock.recv(256)
                    if not data:
                        return "bridge closed the connection"
                    for frame in parser.feed(data):
                        if frame.seq == hb_seq:
                            hb_seq = None
                            self._on_heartbeat_reply(frame)
                        else:
                            self._on_reply(frame, pending)
                except TimeoutError:
                    pass
                now = time.monotonic()
                if hb_seq is not None and now > hb_deadline:
                    return "heartbeat timeout"
                for seq in [s for s, v in pending.items() if now > v[2]]:
                    req = pending.pop(seq)[0]
                    self._result(req, False, "timeout")
        except OSError as exc:
            reason = f"connection error: {exc}"
        finally:
            for req, _t, _d in pending.values():
                self._result(req, False, "link lost")
            try:
                sock.close()
            except OSError:
                pass
        return reason

    # ------------------------------------------------------------------ helpers
    def _next_seq(self):
        self._seq = self._seq % 255 + 1
        return self._seq

    def _drain_commands(self, sock, pending):
        while True:
            try:
                req = self._cmd_q.get_nowait()
            except queue.Empty:
                return
            if sock is None:
                self._result(req, False, "not connected")
                continue
            try:
                seq = self._next_seq()
                frame = self._build(req, seq)
            except (KeyError, ValueError, TypeError) as exc:
                self._result(req, False, f"invalid command: {exc}")
                continue
            sock.sendall(p.encode_frame(frame))
            pending[seq] = (req, frame.type, time.monotonic() + self.timeout_s)

    @staticmethod
    def _build(req, seq):
        kind = req.get("type", "action")
        if kind == "stop_all":
            return p.Frame(p.T_STOP_ALL, seq)
        if kind == "status":
            return p.Frame(p.T_STATUS_REQ, seq)
        param = int(req.get("param", 0))
        if not 0 <= param <= 255:
            raise ValueError("param must be 0..255")
        return p.action_frame(seq, req["payload"], req["action"], param)

    def _on_heartbeat_reply(self, frame):
        mcu_ok = not (frame.type == p.T_NACK and len(frame.args) == 2
                      and frame.args[1] == p.E_BRIDGE_SERIAL_DOWN)
        if mcu_ok != self._mcu_ok:
            self._mcu_ok = mcu_ok
            self._set_state("connected", detail="" if mcu_ok else "microcontroller not connected")

    def _on_reply(self, frame, pending):
        entry = pending.pop(frame.seq, None)
        if entry is None:
            return
        req = entry[0]
        if frame.type == p.T_ACK:
            self._result(req, True, None)
        elif frame.type == p.T_NACK and len(frame.args) == 2:
            self._result(req, False, p.ERROR_NAMES.get(frame.args[1], f"error {frame.args[1]}"))
        elif frame.type == p.T_STATUS and len(frame.args) == 5:
            a = frame.args
            self.bus.publish("payload.status", {"grippers_deg": [a[0], a[1]],
                                                "pumps": [a[2], a[3]],
                                                "watchdog": bool(a[4] & p.FLAG_WATCHDOG)})
            self._result(req, True, None)
        else:
            self._result(req, False, "unexpected reply")

    def _result(self, request, ok, error):
        log.info("Payload %s -> %s", request, "OK" if ok else f"FAILED ({error})")
        self.bus.publish("payload.result", {"request": request, "ok": ok, "error": error})

    def _set_state(self, state, detail="", retry_in=None):
        key = (state, self._mcu_ok)
        if key == self._published and state != "disconnected":
            return
        self._published = key
        log.info("MNFLTY %s %s", state, detail)
        self.bus.publish("mnflty.state", {"state": state, "mcu_ok": self._mcu_ok,
                                          "detail": detail, "retry_in": retry_in})
