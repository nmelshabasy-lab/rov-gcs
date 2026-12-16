"""MNFLTY bridge (runs on the bottomside computer, in the spirit of MAVProxy).

    GCS client(s)  --TCP-->  bridge  --PySerial-->  Arduino
                   <--TCP---         <--PySerial---

* Transport: TCP. Payload commands (close gripper, pump on) must arrive, once, in order.
  UDP can lose or reorder them, and TCP also tells both sides immediately when the link dies.
  Video is different, see PHASE3_GUIDE.md.
* More than one client: every client has its own thread. The bridge rewrites each frame's SEQ
  to its own counter and remembers who asked, so every reply goes back to the right client.
* One thread owns the serial port (queue in, parsed frames out). It reconnects with back-off.
* Every frame in both directions goes to logs/mnflty_traffic.log.

Run:  python -m gcs.mnflty.bridge
"""
import argparse
import logging
import queue
import socket
import socketserver
import threading
import time
from logging.handlers import RotatingFileHandler

from . import protocol as p

log = logging.getLogger("gcs.mnflty.bridge")
traffic = logging.getLogger("mnflty.traffic")
ROUTE_TTL_S = 5.0


class ClientConn:
    def __init__(self, cid, addr):
        self.id = cid
        self.addr = addr
        self.outq = queue.Queue(maxsize=200)

    def send(self, frame):
        try:
            self.outq.put_nowait(p.encode_frame(frame))
        except queue.Full:
            log.warning("Client %s send queue full, dropping a reply", self.id)


class Bridge:
    def __init__(self, cfg):
        self.host = cfg["host"]
        self.port = cfg["port"]
        self.serial_port = cfg["serial_port"]
        self.baud = cfg["baud"]
        self.settle_s = float(cfg["settle_s"])
        self.retry_min = float(cfg["retry_min_s"])
        self.retry_max = float(cfg["retry_max_s"])
        self.serial_ok = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._clients = {}
        self._routes = {}        # bridge_seq -> (client_id, original_seq, acked_type, time)
        self._seq = 0
        self._next_client = 1
        self._write_q = queue.Queue(maxsize=200)
        self._server = None
        self._threads = []

    # ------------------------------------------------------------------ lifecycle
    def start(self):
        self._server = _Server((self.host, self.port), _Handler, self)
        self.port = self._server.server_address[1]   # useful when port 0 was requested
        for target, name in ((self._server.serve_forever, "bridge-tcp"),
                             (self._serial_loop, "bridge-serial")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("Bridge listening on %s:%s, serial %s @ %s", self.host, self.port,
                 self.serial_port, self.baud)

    def stop(self):
        self._stop.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()
        for t in self._threads:
            t.join(timeout=2)

    # ------------------------------------------------------------------ clients
    def add_client(self, addr):
        with self._lock:
            conn = ClientConn(self._next_client, addr)
            self._next_client += 1
            self._clients[conn.id] = conn
        log.info("Client %s connected from %s:%s (%d total)", conn.id, *addr[:2],
                 len(self._clients))
        return conn

    def remove_client(self, conn):
        with self._lock:
            self._clients.pop(conn.id, None)
            for seq in [s for s, r in self._routes.items() if r[0] == conn.id]:
                del self._routes[seq]
        log.info("Client %s disconnected (%d left)", conn.id, len(self._clients))

    def from_client(self, conn, frame):
        self._log(f"client {conn.id} -> bridge", p.encode_frame(frame), frame)
        if frame.type not in p.COMMAND_TYPES:
            log.warning("Client %s sent a non-command frame, ignored", conn.id)
            return
        if not self.serial_ok:
            self._reply(conn, p.nack(frame.seq, frame.type, p.E_BRIDGE_SERIAL_DOWN))
            return
        with self._lock:
            self._seq = self._seq % 255 + 1
            bseq = self._seq
            self._routes[bseq] = (conn.id, frame.seq, frame.type, time.monotonic())
        data = p.encode(frame.type, bseq, frame.args)
        try:
            self._write_q.put_nowait(data)
        except queue.Full:
            self._reply(conn, p.nack(frame.seq, frame.type, p.E_BRIDGE_BUSY))

    def _reply(self, conn, frame):
        self._log(f"bridge -> client {conn.id}", p.encode_frame(frame), frame)
        conn.send(frame)

    # ------------------------------------------------------------------ serial side
    def _from_serial(self, frame):
        self._log("serial -> bridge", p.encode_frame(frame), frame)
        with self._lock:
            if frame.seq == 0:                    # unsolicited (for example a CRC complaint)
                targets = [(c, frame) for c in self._clients.values()]
            else:
                route = self._routes.pop(frame.seq, None)
                conn = self._clients.get(route[0]) if route else None
                if not route or not conn:
                    log.debug("Unrouted reply seq=%s dropped", frame.seq)
                    return
                targets = [(conn, p.Frame(frame.type, route[1], frame.args))]
        for conn, f in targets:
            self._reply(conn, f)

    def _set_serial(self, ok):
        if ok == self.serial_ok:
            return
        self.serial_ok = ok
        (log.warning if not ok else log.info)("Serial %s %s", self.serial_port,
                                               "connected" if ok else "DOWN")
        if not ok:
            with self._lock:
                pending = list(self._routes.items())
                self._routes.clear()
                clients = dict(self._clients)
            for _bseq, (cid, oseq, ftype, _t) in pending:
                if cid in clients:
                    self._reply(clients[cid], p.nack(oseq, ftype, p.E_BRIDGE_SERIAL_DOWN))

    def _expire_routes(self):
        cutoff = time.monotonic() - ROUTE_TTL_S
        with self._lock:
            for seq in [s for s, r in self._routes.items() if r[3] < cutoff]:
                del self._routes[seq]

    def _serial_loop(self):
        import serial  # imported here so tests of the protocol do not need pyserial

        backoff = self.retry_min
        while not self._stop.is_set():
            try:
                ser = serial.serial_for_url(self.serial_port, baudrate=self.baud,
                                            timeout=0.02, write_timeout=1)
            except (serial.SerialException, OSError, ValueError) as exc:
                log.warning("Cannot open %s (%s); retry in %.1fs", self.serial_port, exc, backoff)
                self._set_serial(False)
                self._stop.wait(backoff)
                backoff = min(backoff * 2, self.retry_max)
                continue
            self._stop.wait(self.settle_s)   # an Arduino resets when the port opens
            while not self._write_q.empty():  # stale commands from before the reconnect
                self._write_q.get_nowait()
            backoff = self.retry_min
            parser = p.FrameParser()
            self._set_serial(True)
            last_cleanup = time.monotonic()
            try:
                while not self._stop.is_set():
                    while True:
                        try:
                            data = self._write_q.get_nowait()
                        except queue.Empty:
                            break
                        self._log("bridge -> serial", data, p.FrameParser().feed(data)[0])
                        ser.write(data)
                    chunk = ser.read(64)
                    for frame in parser.feed(chunk):
                        self._from_serial(frame)
                    if time.monotonic() - last_cleanup > 1.0:
                        self._expire_routes()
                        last_cleanup = time.monotonic()
            except (serial.SerialException, OSError) as exc:
                log.warning("Serial error: %s", exc)
            finally:
                try:
                    ser.close()
                except (serial.SerialException, OSError):
                    pass
                self._set_serial(False)

    # ------------------------------------------------------------------ logging
    @staticmethod
    def _log(direction, data, frame):
        traffic.info("%-18s %-40s | %s", direction, p.describe(frame), data.hex(" "))


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, address, handler, bridge):
        super().__init__(address, handler)
        self.bridge = bridge


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        bridge = self.server.bridge
        sock = self.request
        sock.settimeout(0.05)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        conn = bridge.add_client(self.client_address)
        parser = p.FrameParser()
        try:
            while not bridge._stop.is_set():
                try:
                    data = sock.recv(256)
                    if not data:
                        break
                    for frame in parser.feed(data):
                        bridge.from_client(conn, frame)
                except TimeoutError:
                    pass
                while True:
                    try:
                        sock.sendall(conn.outq.get_nowait())
                    except queue.Empty:
                        break
        except OSError as exc:
            log.info("Client %s connection error: %s", conn.id, exc)
        finally:
            bridge.remove_client(conn)


def main():
    parser = argparse.ArgumentParser(description="MNFLTY bridge (bottomside)")
    parser.add_argument("--config", default="config/config.json")
    args = parser.parse_args()

    from gcs.config.loader import load_config
    cfg = load_config(args.config)["bridge"]
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(threadName)s: %(message)s")
    import os
    os.makedirs(os.path.dirname(cfg["traffic_log"]) or ".", exist_ok=True)
    handler = RotatingFileHandler(cfg["traffic_log"], maxBytes=2_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    traffic.addHandler(handler)
    traffic.setLevel(logging.INFO)
    traffic.propagate = False

    bridge = Bridge(cfg)
    bridge.start()
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.stop()


if __name__ == "__main__":
    main()
