"""Pretend Arduino for testing the bridge without hardware.

The bridge opens it as a "serial port" through the URL socket://127.0.0.1:7000 (a PySerial
feature, so no virtual COM ports are needed).   python tools/fake_arduino.py
Stop it (Ctrl+C) and start it again to test the bridge's serial reconnect.
"""
import argparse
import time

from gcs.mnflty.mcu_sim import McuServer


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=7000)
    args = parser.parse_args()
    server = McuServer(args.port, verbose=True)
    server.start()
    print(f"[fake arduino] waiting for the bridge on 127.0.0.1:{server.port}. Ctrl+C to stop.")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        server.stop()


if __name__ == "__main__":
    main()
