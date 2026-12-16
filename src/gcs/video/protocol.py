"""Video transport: JPEG frames cut into UDP packets.

Why JPEG-over-UDP (justification, R31):
* Video is latency-sensitive and loss-tolerant. If a frame is late or damaged, showing the NEXT
  frame is better than waiting. TCP would stall every camera behind one lost packet and let
  latency build up; UDP lets us simply drop what is old.
* JPEG: every frame stands alone (no dependency on earlier frames, so one loss never smears
  the picture), it is cheap to encode on a small bottomside computer, and OpenCV handles it.
* A 640x480 JPEG is 20-60 KB, bigger than one safe UDP packet, so each frame is split into
  chunks of at most 1200 bytes and reassembled by the viewer; incomplete frames are dropped.

Packet = 15-byte header + chunk of JPEG data:
    magic "MV" (2) | camera id (1) | frame id (4) | chunk index (2) | chunk count (2) |
    sender timestamp in ms (4) | data
"""
import struct
from collections import namedtuple

HEADER = struct.Struct(">2sBIHHI")
MAGIC = b"MV"
CHUNK_BYTES = 1200
MAX_CHUNKS = 1024        # 1.2 MB, far more than any frame we expect
MAX_CAMERAS = 4

Packet = namedtuple("Packet", "camera frame_id index count ts_ms data")


def split_frame(camera, frame_id, jpeg, ts_ms, chunk_bytes=CHUNK_BYTES):
    """Cut one JPEG into packets ready to send."""
    pieces = [jpeg[i:i + chunk_bytes] for i in range(0, len(jpeg), chunk_bytes)] or [b""]
    if len(pieces) > MAX_CHUNKS:
        raise ValueError("frame too large")
    return [HEADER.pack(MAGIC, camera, frame_id & 0xFFFFFFFF, i, len(pieces), ts_ms & 0xFFFFFFFF)
            + piece for i, piece in enumerate(pieces)]


def parse_packet(data):
    """Return a Packet, or None if the datagram is not a valid video packet."""
    if len(data) < HEADER.size:
        return None
    magic, camera, frame_id, index, count, ts_ms = HEADER.unpack_from(data)
    if magic != MAGIC or camera >= MAX_CAMERAS or count == 0 or count > MAX_CHUNKS \
            or index >= count:
        return None
    return Packet(camera, frame_id, index, count, ts_ms, data[HEADER.size:])


def _newer(a, b):
    """True if frame id a is newer than b (32-bit wrap-around safe)."""
    return a != b and ((a - b) & 0xFFFFFFFF) < 0x80000000


class Reassembler:
    """Puts chunks back together. Keeps only the newest frame of each camera.

    An unfinished older frame is thrown away as soon as a newer one starts (no waiting for
    lost chunks, so latency cannot build up). Late or duplicate chunks are ignored.
    """

    def __init__(self):
        self._state = {}          # camera -> dict(frame_id, count, chunks, ts_ms, done)
        self.dropped_frames = 0

    def feed(self, packet):
        """Returns (camera, frame_id, ts_ms, jpeg_bytes) when a frame is complete, else None."""
        st = self._state.get(packet.camera)
        if st is None or _newer(packet.frame_id, st["frame_id"]):
            if st is not None and not st["done"]:
                self.dropped_frames += 1
            st = {"frame_id": packet.frame_id, "count": packet.count, "chunks": {},
                  "ts_ms": packet.ts_ms, "done": False}
            self._state[packet.camera] = st
        elif packet.frame_id != st["frame_id"] or st["done"] or packet.count != st["count"]:
            return None               # older frame, duplicate of a finished one, or inconsistent
        st["chunks"][packet.index] = packet.data
        if len(st["chunks"]) == st["count"]:
            st["done"] = True
            jpeg = b"".join(st["chunks"][i] for i in range(st["count"]))
            return packet.camera, st["frame_id"], st["ts_ms"], jpeg
        return None
