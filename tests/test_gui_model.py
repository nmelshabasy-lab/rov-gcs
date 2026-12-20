import logging

import numpy as np

from gcs.gui.model import CAMERA_STALE_S, DashboardModel, GuiLogHandler, LogBuffer


def test_camera_goes_offline_when_frames_stop_and_recovers():
    m = DashboardModel(camera_slots=(0, 1))
    frame = np.zeros((2, 2, 3), np.uint8)
    m.apply("video.camera_state", {"camera": 0, "online": True}, now=0.0)
    m.apply("video.frame", {"camera": 0, "frame": frame, "fps": 15, "latency_ms": 3}, now=0.0)
    assert m.camera_view(0, now=0.5)[0] == "live"
    assert m.camera_view(0, now=CAMERA_STALE_S + 0.5) == ("offline", "frames stopped")
    m.apply("video.frame", {"camera": 0, "frame": frame, "fps": 15, "latency_ms": 3},
            now=10.0)
    assert m.camera_view(0, now=10.1)[0] == "live"


def test_unconfigured_camera_is_offline_not_a_crash():
    m = DashboardModel(camera_slots=(0,))
    assert m.camera_view(3, now=0.0) == ("offline", "not configured")


def test_alerts_cover_each_failure():
    m = DashboardModel(camera_slots=(0,))
    m.apply("vehicle.link", {"connected": False}, now=0.0)
    m.apply("vehicle.failsafe", {"active": True, "reasons": ["link_lost"]}, now=0.0)
    m.apply("mnflty.state", {"state": "disconnected", "mcu_ok": None, "detail": "x",
                             "retry_in": 1}, now=0.0)
    m.apply("vehicle.telemetry", {"battery_pct": 10, "battery_v": 14.0, "failsafe": ["link_lost"]},
            now=0.0)
    texts = [t for _level, t in m.alerts(now=0.0)]
    assert "Vehicle link lost" in texts
    assert any("Failsafe active: link_lost" in t for t in texts)
    assert "Payload bridge not connected" in texts
    assert any("Battery low" in t for t in texts)
    assert any("Camera 0 offline" in t for t in texts)


def test_clean_state_has_no_errors():
    m = DashboardModel(camera_slots=())
    m.apply("vehicle.link", {"connected": True}, now=0.0)
    m.apply("mnflty.state", {"state": "connected", "mcu_ok": True, "detail": ""}, now=0.0)
    assert [lvl for lvl, _ in m.alerts(now=0.0) if lvl == "error"] == []


def test_payload_status_is_shown_and_watchdog_warned():
    m = DashboardModel(camera_slots=())
    m.apply("payload.status", {"grippers_deg": [150, 30], "pumps": [255, 0],
                               "watchdog": True}, now=1.0)
    assert m.payload["grippers_deg"] == [150, 30] and m.payload["pumps"] == [255, 0]
    assert any("safe mode" in t for _l, t in m.alerts(now=1.0))


def test_log_buffer_filters_by_severity():
    buf = LogBuffer()
    buf.add(logging.DEBUG, "d")
    buf.add(logging.INFO, "i")
    buf.add(logging.WARNING, "w")
    buf.add(logging.ERROR, "e")
    assert buf.lines("debug") == ["d", "i", "w", "e"]
    assert buf.lines("warning") == ["w", "e"]


def test_gui_log_handler_works_from_another_thread_and_never_blocks():
    import threading
    handler = GuiLogHandler(maxsize=3)
    logger = logging.getLogger("test.gui.handler")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        t = threading.Thread(target=lambda: [logger.info("msg %d", i) for i in range(10)])
        t.start()
        t.join(timeout=5)
        assert not t.is_alive()             # full queue drops records instead of blocking
        assert handler.records.qsize() == 3
    finally:
        logger.removeHandler(handler)
