"""Simple video window for testing: shows every camera with an FPS / latency overlay.

Press q in the window to quit.  (The real on-screen grid is built in Phase 4.)
    python tools/view_video.py
"""
import time

import cv2
import numpy as np

from gcs.bus.event_bus import EventBus
from gcs.config.loader import load_config
from gcs.video.viewer import VideoViewer

W, H = 480, 360


def tile(camera, info):
    if info is None or not info["online"]:
        img = np.zeros((H, W, 3), np.uint8)
        text = f"CAM {camera}  OFFLINE"
        colour = (60, 60, 255)
    else:
        img = cv2.resize(info["frame"], (W, H))
        lat = info["latency_ms"]
        text = f"CAM {camera}  {info['fps']:.0f} FPS" + (f"  {lat} ms" if lat is not None else "")
        colour = (80, 255, 80)
    cv2.putText(img, text, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, colour, 2)
    return img


def main():
    cfg = load_config("config/config.json")
    bus = EventBus()
    frames_q = bus.subscribe_queue("video.frame", maxsize=16)
    state_q = bus.subscribe_queue("video.camera_state", maxsize=16)
    viewer = VideoViewer(bus, cfg["video"])
    viewer.start()
    cameras = [c["id"] for c in cfg["video"]["streamer"]["cameras"]] or [0]
    info = {}
    try:
        while True:
            while not frames_q.empty():
                m = frames_q.get_nowait()
                info[m["camera"]] = {"online": True, **m}
            while not state_q.empty():
                m = state_q.get_nowait()
                if not m["online"] and m["camera"] in info:
                    info[m["camera"]]["online"] = False
            tiles = [tile(c, info.get(c)) for c in cameras]
            while len(tiles) % 2:
                tiles.append(np.zeros((H, W, 3), np.uint8))
            rows = [np.hstack(tiles[i:i + 2]) for i in range(0, len(tiles), 2)]
            cv2.imshow("ROV cameras (q to quit)", np.vstack(rows))
            if cv2.waitKey(30) & 0xFF == ord("q"):
                break
            time.sleep(0.001)
    except KeyboardInterrupt:
        pass
    finally:
        viewer.stop()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
