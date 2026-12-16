"""Software model of the Arduino program, for testing without hardware.

It follows exactly the same rules as arduino/mnflty_payloads/mnflty_payloads.ino.
"""
import socket
import threading
import time

from . import protocol as p

GRIP_OPEN_DEG = 30
GRIP_CLOSE_DEG = 150


class McuSimulator:
    def __init__(self, now=0.0):
        self.parser = p.FrameParser()
        self.grip = [GRIP_OPEN_DEG, GRIP_OPEN_DEG]
        self.pump = [0, 0]
        self.watchdog_tripped = False
        self.last_rx = now
        self._bad_crc_seen = 0
        self._bad_length_seen = 0

    def feed(self, data, now):
        """Feed received bytes; return a list of reply frames."""
        replies = []
        frames = self.parser.feed(data)
        if self.parser.bad_crc != self._bad_crc_seen:
            replies += [p.nack(0, 0, p.E_BAD_CRC)] * (self.parser.bad_crc - self._bad_crc_seen)
            self._bad_crc_seen = self.parser.bad_crc
        if self.parser.bad_length != self._bad_length_seen:
            replies += ([p.nack(0, 0, p.E_BAD_LENGTH)]
                        * (self.parser.bad_length - self._bad_length_seen))
            self._bad_length_seen = self.parser.bad_length
        for frame in frames:
            replies.append(self.handle(frame, now))
        return replies

    def tick(self, now):
        """Watchdog: no valid frame for WATCHDOG_MS -> pumps off, grippers hold."""
        if not self.watchdog_tripped and (now - self.last_rx) * 1000 > p.WATCHDOG_MS:
            self.pump = [0, 0]
            self.watchdog_tripped = True

    def handle(self, frame, now):
        was_tripped = self.watchdog_tripped   # reported once, then normal operation resumes
        self.last_rx = now
        self.watchdog_tripped = False
        t, seq, a = frame.type, frame.seq, frame.args
        if t == p.T_HEARTBEAT:
            return p.ack(seq, t) if not a else p.nack(seq, t, p.E_BAD_LENGTH)
        if t == p.T_STATUS_REQ:
            if a:
                return p.nack(seq, t, p.E_BAD_LENGTH)
            return p.status_frame(seq, self.grip[0], self.grip[1], self.pump[0], self.pump[1],
                                  p.FLAG_WATCHDOG if was_tripped else 0)
        if t == p.T_STOP_ALL:
            if a:
                return p.nack(seq, t, p.E_BAD_LENGTH)
            self.pump = [0, 0]
            return p.ack(seq, t)
        if t == p.T_ACTION:
            return self._action(seq, a)
        return p.nack(seq, t, p.E_UNKNOWN_TYPE)

    def _action(self, seq, a):
        t = p.T_ACTION
        if len(a) != 3:
            return p.nack(seq, t, p.E_BAD_LENGTH)
        payload, action, param = a
        if payload not in p.PAYLOAD_NAMES:
            return p.nack(seq, t, p.E_UNKNOWN_PAYLOAD)
        if action not in p.ACTION_NAMES:
            return p.nack(seq, t, p.E_UNKNOWN_ACTION)
        is_gripper = payload in p.GRIPPERS
        if (is_gripper and action not in p.GRIPPER_ACTIONS) or \
                (not is_gripper and action not in p.PUMP_ACTIONS):
            return p.nack(seq, t, p.E_WRONG_PAYLOAD_KIND)
        if action == p.A_SET_POSITION and param > p.MAX_GRIPPER_DEG:
            return p.nack(seq, t, p.E_BAD_PARAM)
        i = (payload - 1) if is_gripper else (payload - 3)
        if action == p.A_OPEN:
            self.grip[i] = GRIP_OPEN_DEG
        elif action == p.A_CLOSE:
            self.grip[i] = GRIP_CLOSE_DEG
        elif action == p.A_SET_POSITION:
            self.grip[i] = param
        elif action == p.A_PUMP_ON:
            self.pump[i] = 255
        elif action == p.A_PUMP_OFF:
            self.pump[i] = 0
        elif action == p.A_SET_SPEED:
            self.pump[i] = param
        # A_STOP: gripper holds its position (nothing to change in this instant model)
        return p.ack(seq, t)


class McuServer(threading.Thread):
    """Serves a McuSimulator over TCP so PySerial can open it as socket://127.0.0.1:<port>.

    This stands in for a USB serial port + Arduino, with no drivers needed (works on Windows).
    """

    def __init__(self, port=0, verbose=False):
        super().__init__(name="mcu-server", daemon=True)
        self._server = socket.socket()
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", port))
        self._server.listen(1)
        self._server.settimeout(0.1)
        self.port = self._server.getsockname()[1]
        self.verbose = verbose
        self.mcu = McuSimulator(time.monotonic())
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()
        self.join(timeout=2)
        self._server.close()

    def _say(self, text):
        if self.verbose:
            print(f"[fake arduino] {text}", flush=True)

    def run(self):
        while not self._stop_event.is_set():
            try:
                conn, _ = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self._say("bridge connected")
            self.mcu = McuSimulator(time.monotonic())
            self._serve(conn)
            self._say("bridge disconnected")

    def _serve(self, conn):
        conn.settimeout(0.05)
        last_print = 0.0
        try:
            while not self._stop_event.is_set():
                try:
                    data = conn.recv(256)
                    if not data:
                        return
                    for reply in self.mcu.feed(data, time.monotonic()):
                        conn.sendall(p.encode_frame(reply))
                except TimeoutError:
                    pass
                tripped_before = self.mcu.watchdog_tripped
                self.mcu.tick(time.monotonic())
                if self.mcu.watchdog_tripped and not tripped_before:
                    self._say("WATCHDOG: no frames for 2 s -> pumps off")
                if self.verbose and time.monotonic() - last_print > 1.0:
                    last_print = time.monotonic()
                    self._say(f"grippers={self.mcu.grip} deg  pumps={self.mcu.pump}"
                              f"{'  SAFE MODE' if self.mcu.watchdog_tripped else ''}")
        except OSError:
            pass
        finally:
            conn.close()
