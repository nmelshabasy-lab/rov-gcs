"""Camera streamer (runs on the bottomside computer): up to four cameras -> UDP -> GCS.

Each camera has its own thread. A camera whose "source" is a number (0, 1, ...) or a path/URL
is read with OpenCV; "test" makes a moving test picture so you can try everything without
cameras. If a camera disappears, the thread keeps trying to reopen it.

Run:  python -m gcs.video.streamer
"""
import argparse
import logging
import socket
import threading
import time

from .protocol import MAX_CAMERAS, split_frame

log = logging.getLogger("gcs.video.streamer")


def test_pattern(camera, n, width, height):
    import cv2
    import numpy as np

    colors = [(120, 60, 20), (20, 100, 40), (30, 50, 130), (110, 90, 20)]
    img = np.full((height, width, 3), colors[camera % 4], dtype=np.uint8)
    x = (n * 8) % max(1, width - 80)
    cv2.rectangle(img, (x, height // 2 - 30), (x + 80, height // 2 + 30), (255, 255, 255), -1)
    cv2.putText(img, f"CAM {camera}  frame {n}", (20, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0,
                (255, 255, 255), 2)
    cv2.putText(img, time.strftime("%H:%M:%S"), (20, height - 20), cv2.FONT_HERSHEY_SIMPLEX,
                0.8, (255, 255, 255), 2)
    return img


class CameraStreamer(threading.Thread):
    def __init__(self, cam_cfg, dest, stop_event):
        super().__init__(name=f"camera-{cam_cfg['id']}", daemon=True)
        self.cam = int(cam_cfg["id"])
        self.source = cam_cfg.get("source", "test")
        self.width = int(cam_cfg.get("width", 640))
        self.height = int(cam_cfg.get("height", 480))
        self.fps = float(cam_cfg.get("fps", 15))
        self.quality = int(cam_cfg.get("quality", 60))
        self.dest = dest
        self._stop_event = stop_event
        self.frames_sent = 0

    def _open(self):
        import cv2
        src = int(self.source) if str(self.source).isdigit() else self.source
        cap = cv2.VideoCapture(src)
        if cap.isOpened():
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
            cap.set(cv2.CAP_PROP_FPS, self.fps)
            return cap
        cap.release()
        return None

    def run(self):
        import cv2

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        cap, frame_id, period = None, 0, 1.0 / self.fps
        next_time = time.monotonic()
        log.info("Camera %d streaming (%s) to %s:%d", self.cam, self.source, *self.dest)
        while not self._stop_event.is_set():
            if self.source == "test":
                frame = test_pattern(self.cam, frame_id, self.width, self.height)
            else:
                if cap is None:
                    cap = self._open()
                    if cap is None:
                        log.warning("Camera %d (%s) not available, retrying", self.cam,
                                    self.source)
                        self._stop_event.wait(2.0)
                        continue
                ok, frame = cap.read()
                if not ok:
                    log.warning("Camera %d stopped delivering frames, reopening", self.cam)
                    cap.release()
                    cap = None
                    continue
            ok, jpeg = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, self.quality])
            if ok:
                ts_ms = int(time.time() * 1000) & 0xFFFFFFFF
                for packet in split_frame(self.cam, frame_id, jpeg.tobytes(), ts_ms):
                    try:
                        sock.sendto(packet, self.dest)
                    except OSError:
                        break          # network hiccup: skip this frame, never crash
                self.frames_sent += 1
                frame_id = (frame_id + 1) & 0xFFFFFFFF
            next_time += period
            delay = next_time - time.monotonic()
            if delay > 0:
                self._stop_event.wait(delay)
            else:
                next_time = time.monotonic()
        if cap is not None:
            cap.release()
        sock.close()


def start_streamers(video_cfg, stop_event):
    streamer_cfg = video_cfg["streamer"]
    dest = (streamer_cfg["dest_host"], int(streamer_cfg["dest_port"]))
    cameras = streamer_cfg["cameras"]
    if len(cameras) > MAX_CAMERAS:
        log.warning("Only the first %d cameras are used", MAX_CAMERAS)
    threads = [CameraStreamer(c, dest, stop_event) for c in cameras[:MAX_CAMERAS]]
    for t in threads:
        t.start()
    return threads


def main():
    parser = argparse.ArgumentParser(description="Camera streamer (bottomside)")
    parser.add_argument("--config", default="config/config.json")
    args = parser.parse_args()
    from gcs.config.loader import load_config
    cfg = load_config(args.config)["video"]
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(threadName)s: %(message)s")
    stop = threading.Event()
    threads = start_streamers(cfg, stop)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=2)


if __name__ == "__main__":
    main()
