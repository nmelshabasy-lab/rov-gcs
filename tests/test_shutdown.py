"""R16: stopping the GCS leaves no running threads and frees every port it opened."""
import os
import socket
import threading

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from gcs.config.loader import load_config
from gcs.services import Services

OUR_THREADS = ("video-", "mavlink", "input-sampler", "admin-client", "mnflty-client")


def _port_free(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def test_services_start_and_stop_cleanly(tmp_path):
    cfg = load_config("config/config.json")
    cfg["profiles_file"] = "config/profiles.json"
    cfg["vehicle"]["connection"] = "udpin:127.0.0.1:14598"   # nothing sends here: link waits
    cfg["mnflty"]["port"] = 5999                             # nothing listens: client backs off
    cfg["video"]["listen_port"] = 0
    cfg["video"]["streamer"]["cameras"] = []
    services = Services(cfg)
    services.start()
    # let every thread do some work: a heartbeat wait, a reconnect attempt, a camera timeout
    threading.Event().wait(1.0)
    alive = services.stop(timeout=5.0)
    assert alive == []
    leftovers = [t.name for t in threading.enumerate()
                 if t.is_alive() and t.name.startswith(OUR_THREADS)]
    assert leftovers == []
    assert _port_free(14598), "MAVLink UDP port still held after stop"


def test_services_stop_is_safe_to_call_twice():
    cfg = load_config("config/config.json")
    cfg["vehicle"]["connection"] = "udpin:127.0.0.1:14597"
    cfg["mnflty"]["port"] = 5998
    cfg["video"]["listen_port"] = 0
    cfg["video"]["streamer"]["cameras"] = []
    services = Services(cfg)
    services.start()
    services.stop(timeout=5.0)
    assert services.stop(timeout=1.0) == []
