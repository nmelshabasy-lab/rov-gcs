"""Builds and starts/stops every topside service, so the headless runner and the GUI share one
wiring. Every thread here is stopped and joined by stop(), and sockets/serial ports are closed
by the thread that opened them (R16)."""
import logging
import threading

from gcs.admin.client import AdminService
from gcs.bus.event_bus import EventBus
from gcs.input.profiles import ProfileManager
from gcs.input.sampler import InputSampler
from gcs.mnflty.client import MnfltyClient
from gcs.vehicle.actions import ActionMapper
from gcs.vehicle.mavlink_link import MavlinkLink
from gcs.video.viewer import VideoViewer

log = logging.getLogger("gcs.services")


class Services:
    def __init__(self, cfg, bus=None):
        self.cfg = cfg
        self.bus = bus or EventBus()
        self.profiles = ProfileManager(cfg["profiles_file"], cfg["input"]["default_profile"])
        self.mapper = ActionMapper(self.bus, cfg["control"])
        self.sampler = InputSampler(self.bus, cfg["input"], self.profiles)
        self.link = MavlinkLink(self.bus, cfg["vehicle"])
        self.admin = AdminService(self.bus, cfg["admin"])
        self.mnflty = MnfltyClient(self.bus, cfg["mnflty"])
        self.viewer = VideoViewer(self.bus, cfg["video"])
        self._threads = [self.sampler, self.link, self.admin, self.mnflty]
        self._started = False

    def start(self):
        if self._started:
            return
        self._started = True
        self.viewer.start()
        for t in self._threads:
            t.start()
        log.info("Services started")

    def stop(self, timeout=3.0):
        """Stop everything and wait. Returns the names of threads still alive (should be [])."""
        if not self._started:
            return []
        self._started = False
        for t in self._threads:
            t.stop()
        self.viewer.stop()
        for t in self._threads:
            t.join(timeout=timeout)
        alive = [t.name for t in self._threads if t.is_alive()]
        alive += [t.name for t in threading.enumerate()
                  if t.name.startswith(("video-", "mavlink", "input-sampler", "admin-client",
                                        "mnflty-client")) and t.is_alive()]
        if alive:
            log.error("Threads still running after stop: %s", alive)
        else:
            log.info("All services stopped cleanly")
        return alive
