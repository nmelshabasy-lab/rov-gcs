"""Pretend ArduSub vehicle so you can test the GCS without hardware.

Run in its own terminal:   python tools/fake_vehicle.py
It sends heartbeats + depth to the GCS, answers arm/disarm and mode changes, and reacts to
MANUAL_CONTROL (heave moves the depth). Stop it to test the link-lost failsafe.
"""
import argparse
import platform
import time

from pymavlink import mavutil

# pymavlink on Windows also binds the *destination* port locally for udpout, which collides
# with the GCS listening on that port (WinError 10013). Pretend we are not on Windows.
platform.system = lambda: "Linux"

MODES = {"STABILIZE": 0, "ALT_HOLD": 2, "MANUAL": 19}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="udpout:127.0.0.1:14550")
    parser.add_argument("--seconds", type=float, default=0, help="stop after N seconds (0=never)")
    args = parser.parse_args()

    mav = mavutil.mavlink_connection(args.out, source_system=1, source_component=1)
    mavlink = mavutil.mavlink
    armed, mode, depth = False, MODES["MANUAL"], 0.0
    last_ctrl, ctrl_warned, last_xyzr = None, False, None
    start = last = next_hb = next_hud = next_print = next_status = time.monotonic()
    print(f"[fake vehicle] sending to {args.out}. Ctrl+C to stop.")

    while args.seconds == 0 or time.monotonic() - start < args.seconds:
        now = time.monotonic()
        dt, last = now - last, now
        if now >= next_hb:
            base = mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED
            if armed:
                base |= mavlink.MAV_MODE_FLAG_SAFETY_ARMED
            mav.mav.heartbeat_send(mavlink.MAV_TYPE_SUBMARINE, mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
                                   base, mode, mavlink.MAV_STATE_ACTIVE)
            next_hb = now + 1.0
        if now >= next_status:
            mav.mav.attitude_send(0, 0.05, -0.02, 1.2, 0, 0, 0)
            mav.mav.sys_status_send(0, 0, 0, 0, 15200, -1, 80, 0, 0, 0, 0, 0, 0)
            next_status = now + 1.0
        if now >= next_hud:
            mav.mav.vfr_hud_send(0, 0, 0, 0, -depth, 0)
            next_hud = now + 0.25

        while True:
            try:
                msg = mav.recv_match(blocking=False)
            except OSError:
                break  # Windows: "port unreachable" (GCS not started yet) is not fatal
            if msg is None:
                break
            kind = msg.get_type()
            if kind == "COMMAND_LONG" and msg.command == mavlink.MAV_CMD_COMPONENT_ARM_DISARM:
                armed = msg.param1 == 1
                mav.mav.command_ack_send(msg.command, mavlink.MAV_RESULT_ACCEPTED)
                print(f"[fake vehicle] {'ARMED' if armed else 'DISARMED'}")
            elif kind == "COMMAND_LONG" and msg.command == mavlink.MAV_CMD_DO_SET_MODE:
                mode = int(msg.param2)
                mav.mav.command_ack_send(msg.command, mavlink.MAV_RESULT_ACCEPTED)
                print(f"[fake vehicle] mode -> {mode}")
            elif kind == "SET_MODE":
                mode = msg.custom_mode
                print(f"[fake vehicle] mode -> {mode}")
            elif kind == "MANUAL_CONTROL":
                last_ctrl, ctrl_warned = now, False
                if armed:
                    depth = max(0.0, depth - (msg.z - 500) / 500 * 0.5 * dt)
                last_xyzr = (msg.x, msg.y, msg.z, msg.r)

        if armed and last_ctrl is not None and now - last_ctrl > 2 and not ctrl_warned:
            print("[fake vehicle] no control from GCS for 2 s (real ArduSub would failsafe)")
            ctrl_warned = True
        if now >= next_print:
            print(f"[fake vehicle] armed={armed} mode={mode} depth={depth:.2f}m "
                  f"last x,y,z,r={last_xyzr}")
            next_print = now + 1.0
        time.sleep(0.005)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
