"""Video viewer (GCS side): receive UDP, reassemble, decode, publish on the bus.

Two threads, so nothing here can block the GUI:
  receiver thread : UDP socket -> Reassembler -> (newest complete JPEG) -> bounded queue
  decoder thread  : queue -> decode (keeps only the newest frame per camera) -> bus

Publishes:
  video.frame         {"camera", "frame" (BGR numpy array), "frame_id", "fps", "latency_ms"}
  video.camera_state  {"camera", "online"}                 when a camera appears / disappears
  video.stats         {"cameras": {id: {"online", "fps", "latency_ms"}}}   once a second

Latency is (arrival time - sender timestamp); it is only meaningful when both computers'
clocks agree (same PC, or NTP/chrony on the ROV). FPS is frames decoded in the last second.
"""
import logging
import queue
import socket
import threading
import time
from collections import deque

from .protocol import MAX_CAMERAS, Reassembler, parse_packet

log = logging.getLogger(__name__)


class CameraTracker:
    """FPS, latency and online/offline state of one camera (pure logic, easy to test)."""

    def __init__(self, offline_after_s=1.0, window_s=1.0):
        self.offline_after_s = offline_after_s
        self.window_s = window_s
        self._times = deque()
        self.online = False
        self.last_frame = None
        self.latency_ms = None

    def on_frame(self, now, latency_ms):
        """Returns True if the camera has just come online."""
        self._times.append(now)
        self.last_frame = now
        self.latency_ms = latency_ms
        came_online = not self.online
        self.online = True
        return came_online

    def check_offline(self, now):
        """Returns True if the camera has just gone offline."""
        if self.online and now - self.last_frame > self.offline_after_s:
            self.online = False
            self._times.clear()
            return True
        return False

    def fps(self, now):
        while self._times and now - self._times[0] > self.window_s:
            self._times.popleft()
        return len(self._times) / self.window_s


def latency_ms(now_wall_ms, sent_ms):
    diff = (now_wall_ms - sent_ms) & 0xFFFFFFFF
    return diff - 0x100000000 if diff >= 0x80000000 else diff


class VideoViewer:
    def __init__(self, bus, cfg):
        self.bus = bus
        self.host = cfg["listen_host"]
        self.port = int(cfg["listen_port"])
        self.offline_after_s = float(cfg["offline_after_s"])
        self.stats_period_s = float(cfg["stats_period_s"])
        self._queue = queue.Queue(maxsize=8)
        self._stop = threading.Event()
        self._sock = None
        self._threads = []
        self.reassembler = Reassembler()
        self.corrupt_frames = 0

    def start(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
        self._sock.bind((self.host, self.port))
        self.port = self._sock.getsockname()[1]
        self._sock.settimeout(0.1)
        for target, name in ((self._receive_loop, "video-receiver"),
                             (self._decode_loop, "video-decoder")):
            t = threading.Thread(target=target, name=name, daemon=True)
            t.start()
            self._threads.append(t)
        log.info("Video viewer listening on %s:%d", self.host, self.port)

    def stop(self):
        self._stop.set()
        for t in self._threads:
            t.join(timeout=2)
        if self._sock:
            self._sock.close()

    # ------------------------------------------------------------------ receiving
    def _receive_loop(self):
        while not self._stop.is_set():
            try:
                data, _addr = self._sock.recvfrom(65535)
            except TimeoutError:
                continue
            except OSError:
                continue          # e.g. Windows "connection reset" from an ICMP error
            packet = parse_packet(data)
            if packet is None:
                continue
            done = self.reassembler.feed(packet)
            if done is None:
                continue
            camera, frame_id, ts_ms, jpeg = done
            item = (camera, frame_id, ts_ms, jpeg)
            try:
                self._queue.put_nowait(item)
            except queue.Full:       # decoder is behind: drop the OLDEST, keep latency low
                try:
                    self._queue.get_nowait()
                    self._queue.put_nowait(item)
                except (queue.Empty, queue.Full):
                    pass

    # ------------------------------------------------------------------ decoding
    def _decode_loop(self):
        import cv2
        import numpy as np

        trackers = {i: CameraTracker(self.offline_after_s) for i in range(MAX_CAMERAS)}
        next_stats = time.monotonic() + self.stats_period_s
        while not self._stop.is_set():
            latest = {}
            try:
                item = self._queue.get(timeout=0.05)
                latest[item[0]] = item
                while True:           # skip older frames of the same camera
                    item = self._queue.get_nowait()
                    latest[item[0]] = item
            except queue.Empty:
                pass
            for camera, frame_id, ts_ms, jpeg in latest.values():
                frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                if frame is None:
                    self.corrupt_frames += 1
                    continue
                now = time.monotonic()
                lat = latency_ms(int(time.time() * 1000) & 0xFFFFFFFF, ts_ms)
                tracker = trackers[camera]
                if tracker.on_frame(now, lat):
                    log.info("Camera %d online", camera)
                    self.bus.publish("video.camera_state", {"camera": camera, "online": True})
                self.bus.publish("video.frame", {"camera": camera, "frame": frame,
                                                 "frame_id": frame_id, "fps": tracker.fps(now),
                                                 "latency_ms": lat})
            now = time.monotonic()
            for camera, tracker in trackers.items():
                if tracker.check_offline(now):
                    log.warning("Camera %d OFFLINE (no frames for %.1fs)", camera,
                                self.offline_after_s)
                    self.bus.publish("video.camera_state", {"camera": camera, "online": False})
            if now >= next_stats:
                next_stats = now + self.stats_period_s
                self.bus.publish("video.stats", {"cameras": {
                    c: {"online": t.online, "fps": round(t.fps(now), 1),
                        "latency_ms": t.latency_ms if t.online else None}
                    for c, t in trackers.items() if t.last_frame is not None}})
