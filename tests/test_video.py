import time

import pytest

from gcs.video import protocol as vp
from gcs.video.viewer import CameraTracker, latency_ms


def packets(camera, frame_id, size=5000, ts=1000):
    data = bytes(range(256)) * (size // 256 + 1)
    jpeg = data[:size]
    return jpeg, [vp.parse_packet(x) for x in vp.split_frame(camera, frame_id, jpeg, ts)]


def test_split_and_reassemble():
    jpeg, pkts = packets(2, 7)
    assert len(pkts) == 5
    r = vp.Reassembler()
    done = [r.feed(p) for p in pkts]
    assert done[:-1] == [None] * 4
    camera, frame_id, ts, out = done[-1]
    assert (camera, frame_id, ts, out) == (2, 7, 1000, jpeg)


def test_out_of_order_and_duplicate_chunks():
    jpeg, pkts = packets(0, 1)
    r = vp.Reassembler()
    result = None
    for p in [pkts[3], pkts[0], pkts[0], pkts[4], pkts[2], pkts[1]]:
        result = r.feed(p) or result
    assert result[3] == jpeg
    assert r.feed(pkts[0]) is None            # late duplicate after completion is ignored


def test_incomplete_old_frame_is_dropped_for_newer_one():
    _, old = packets(1, 10)
    jpeg_new, new = packets(1, 11)
    r = vp.Reassembler()
    for p in old[:3]:
        r.feed(p)                              # frame 10 never completes
    results = [r.feed(p) for p in new]
    assert results[-1][1] == 11 and results[-1][3] == jpeg_new
    assert r.dropped_frames == 1
    assert r.feed(old[4]) is None              # straggler from the old frame is ignored


def test_cameras_are_independent():
    r = vp.Reassembler()
    j0, p0 = packets(0, 1, 2000)
    j1, p1 = packets(1, 1, 2000)
    out = []
    for a, b in zip(p0, p1):
        out += [r.feed(a), r.feed(b)]
    got = {x[0]: x[3] for x in out if x}
    assert got == {0: j0, 1: j1}


def test_frame_id_wraparound():
    r = vp.Reassembler()
    _, a = packets(0, 0xFFFFFFFF, 100)
    _, b = packets(0, 0, 100)
    assert r.feed(a[0]) is not None
    assert r.feed(b[0]) is not None            # 0 is "newer" than 0xFFFFFFFF


def test_bad_packets_rejected():
    assert vp.parse_packet(b"short") is None
    assert vp.parse_packet(b"XX" + bytes(20)) is None
    bad_camera = vp.HEADER.pack(vp.MAGIC, 9, 0, 0, 1, 0) + b"x"
    assert vp.parse_packet(bad_camera) is None
    bad_index = vp.HEADER.pack(vp.MAGIC, 0, 0, 5, 2, 0) + b"x"
    assert vp.parse_packet(bad_index) is None


def test_tracker_fps_and_offline_online():
    t = CameraTracker(offline_after_s=1.0)
    assert not t.online
    assert t.on_frame(0.0, 10) is True         # just came online
    for i in range(1, 15):
        assert t.on_frame(i / 15, 10) is False
    assert 14 <= t.fps(14 / 15) <= 15
    assert not t.check_offline(1.5)            # last frame 0.57 s ago
    assert t.check_offline(3.0) is True        # silent for > 1 s: offline
    assert t.fps(3.0) == 0
    assert t.check_offline(3.5) is False       # reported only once
    assert t.on_frame(4.0, 12) is True         # recovers automatically


def test_latency_handles_wraparound():
    assert latency_ms(1050, 1000) == 50
    assert latency_ms(10, 0xFFFFFFF0) == 26


def test_pipeline_end_to_end_and_offline_recovery():
    pytest.importorskip("cv2")
    import socket
    import threading

    from gcs.bus.event_bus import EventBus
    from gcs.video.streamer import CameraStreamer
    from gcs.video.viewer import VideoViewer
    from helpers import get_from

    bus = EventBus()
    frames = bus.subscribe_queue("video.frame", maxsize=200)
    states = bus.subscribe_queue("video.camera_state", maxsize=50)
    viewer = VideoViewer(bus, {"listen_host": "127.0.0.1", "listen_port": 0,
                               "offline_after_s": 0.5, "stats_period_s": 0.5})
    viewer.start()
    streamers = []

    def start_stream(cam):
        stop = threading.Event()
        s = CameraStreamer({"id": cam, "source": "test", "width": 320, "height": 240,
                            "fps": 20, "quality": 50}, ("127.0.0.1", viewer.port), stop)
        s.start()
        streamers.append((s, stop))
        return stop

    try:
        stop0 = start_stream(0)
        start_stream(1)
        # Either camera may come online first, so wait until both have been seen.
        online_cameras = set()
        deadline = time.monotonic() + 5.0
        while online_cameras != {0, 1}:
            remaining = deadline - time.monotonic()
            assert remaining > 0, f"Cameras not online: {online_cameras}"
            state = get_from(states, timeout=remaining)
            if state["online"]:
                online_cameras.add(state["camera"])
        f = get_from(frames, match=lambda m: m["camera"] == 0)
        assert f["frame"].shape == (240, 320, 3) and f["fps"] > 0

        stop0.set()                                  # camera 0 "unplugged"
        assert get_from(states, match=lambda m: m["camera"] == 0 and not m["online"])
        start_stream(0)                              # ... and plugged back in
        assert get_from(states, match=lambda m: m["camera"] == 0 and m["online"])
    finally:
        for s, stop in streamers:
            stop.set()
        viewer.stop()
        socket.socket().close()