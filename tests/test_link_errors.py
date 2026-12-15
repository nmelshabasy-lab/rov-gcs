from gcs.bus.event_bus import EventBus
from gcs.vehicle.mavlink_link import MavlinkLink

CFG = {"connection": "udpin:127.0.0.1:0", "control_rate_hz": 20, "telemetry_rate_hz": 2,
       "input_timeout_s": 1.0, "link_timeout_s": 3.0, "command_timeout_s": 3.0}


class ResettingMaster:
    """Behaves like a Windows UDP socket whose peer disappeared."""

    def recv_match(self, blocking=False):
        raise ConnectionResetError(10054, "connection forcibly closed")


def test_read_survives_connection_reset():
    link = MavlinkLink(EventBus(), CFG)
    link.master = ResettingMaster()
    link._read_messages()  # must not raise


def test_guard_swallows_send_errors():
    def boom():
        raise OSError("network down")

    MavlinkLink._guard(boom)  # must not raise
